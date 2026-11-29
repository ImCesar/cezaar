"""Implementation of the `fleet` CLI: the fleet on the Herdr app, talking in rooms.

Python 3.9+, stdlib only, run with -I. Drives git (worktrees, merges), `room` (channels and
threads), `herdr-app do` (spaces, tabs) and `hc` (members run as Herdr sub-agents under the lead).

Exit codes: 0 ok, 2 bad usage, 3 refused by state, 4 an external tool failed.
"""

import argparse
import contextlib
import fcntl
import json
import shlex
import shutil
import time
import os
import re
import secrets
import subprocess
import sys
import uuid

NAME = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
# git cannot hold a branch that is also a folder of branches, so the integration branch
# lives beside the thread branches: fleet/<run>/integration and fleet/<run>/<task>.
RESERVED_TASKS = ("integration", "lead")
STAGES = ("solution-design", "architecture", "execution", "validation")
# The stages a new run has, by its starting input (architecture with solution design is the one allowed pair).
STAGES_BY_INPUT = {"problem": list(STAGES), "solutionDesign": ["architecture", "execution", "validation"],
                   "architecture": ["execution"], "architecture+solutionDesign": ["execution", "validation"]}
# The input a stage starts from, and its file under outputs/.
STAGE_INPUT = {"solution-design": "problem", "architecture": "solutionDesign", "execution": "architecture"}
INPUT_FILES = {"problem": "problem.md", "solutionDesign": "solution-design.md", "architecture": "architecture.md"}
CONFIG_KEYS = {"maxThreads": int, "verify": str, "teardown": str, "try": str}


class Refused(Exception):
    def __init__(self, message, code=3):
        super().__init__(message)
        self.code = code


# ---------- paths and run state ----------

def plugin_root():
    return os.path.dirname(os.path.dirname(os.path.realpath(os.environ.get("APP_FLEET_CLI_PATH") or __file__)))


def home():
    h = os.environ.get("APP_FLEET_HOME") or os.path.expanduser("~/.app-fleet")
    os.makedirs(h, exist_ok=True)
    return os.path.realpath(h)


def check_name(kind, value):
    if not NAME.match(value or ""):
        raise Refused(f"fleet: bad {kind} name {value!r} (use a-z 0-9 _ -)", 2)
    return value


def run_dir(name):
    return os.path.join(home(), "runs", check_name("run", name))


def load_run(name):
    path = os.path.join(run_dir(name), "run.json")
    try:
        with open(path) as fh:
            return json.load(fh)
    except FileNotFoundError:
        raise Refused(f"fleet: no run {name!r} (start one with `fleet lead`)", 3)


def save_run(run):
    d = run_dir(run["run"])
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, "run.json")
    tmp = f"{path}.{os.getpid()}.{secrets.token_hex(3)}.tmp"
    with open(tmp, "w") as fh:
        json.dump(run, fh, indent=1)
        fh.write("\n")
    os.replace(tmp, path)


@contextlib.contextmanager
def run_lock(name):
    """One state-changing fleet command per run at a time: they read, work, then save run.json."""
    d = os.path.join(home(), "locks")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, f"{check_name('run', name)}.lock"), "a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def run_stages(run):
    """The run's stages; a run from before stages has only execution."""
    return run.get("stages") or ["execution"]


def outputs_dir(run):
    return os.path.join(run_dir(run["run"]), "outputs")


def rooms_root(run):
    return os.path.join(run_dir(run["run"]), "rooms")


# ---------- external tools ----------

def tool(argv, env=None, cwd=None, check=False):
    try:
        r = subprocess.run(argv, capture_output=True, text=True, env=env, cwd=cwd)
    except FileNotFoundError:
        raise Refused(f"fleet: {argv[0]} is not installed or not on PATH", 4)
    if check and r.returncode != 0:
        raise Refused(f"fleet: {' '.join(argv[:3])} failed: {(r.stderr or r.stdout).strip()}", 4)
    return r


def rooms_scripts():
    """This repo's rooms scripts folder, when fleet sits beside the rooms plugin (else None)."""
    d = os.path.join(os.path.dirname(plugin_root()), "rooms", "scripts")
    return d if os.access(os.path.join(d, "room"), os.X_OK) else None


def room_cli():
    """The room beside fleet, else the one on PATH. In a Claude session the installed rooms plugin puts
    its own scripts first on PATH, which can be older than this repo's."""
    d = rooms_scripts()
    return os.path.join(d, "room") if d else "room"


def installed_rooms_scripts():
    """The scripts folders of installed rooms plugins, as Claude records them."""
    cfg = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
    try:
        with open(os.path.join(cfg, "plugins", "installed_plugins.json")) as fh:
            plugins = json.load(fh).get("plugins", {})
    except (OSError, ValueError, AttributeError):
        return []
    out = []
    for key, entries in plugins.items() if isinstance(plugins, dict) else []:
        if key.split("@")[0] == "rooms":
            for e in entries if isinstance(entries, list) else []:
                if isinstance(e, dict) and e.get("installPath"):
                    out.append(os.path.join(e["installPath"], "scripts"))
    return out


def member_path(run):
    """The PATH members and the lead get: this repo's rooms scripts first, then the run's PATH, then the
    installed rooms plugin's scripts. That plugin adds its scripts to the front of PATH only when they
    are missing, so already listing them last keeps this repo's `room` in front."""
    base = (run.get("path") or os.environ.get("PATH", "")).split(":")
    first = [rooms_scripts()] if rooms_scripts() else []
    last = installed_rooms_scripts()
    parts = first + [p for p in base if p and p not in first and p not in last] + last
    return ":".join(dict.fromkeys(parts))


def room(run, *args, check=True):
    env = {**os.environ, "ROOMS_ROOT": rooms_root(run)}
    return tool([room_cli(), *args], env=env, check=check)


def herdr(*args):
    """`herdr-app do <args>`; returns the parsed JSON reply."""
    r = tool(["herdr-app", "do", *args])
    try:
        reply = json.loads(r.stdout or "{}")
    except ValueError:
        reply = {}
    if r.returncode != 0 or (isinstance(reply, dict) and "error" in reply):
        raise Refused(f"fleet: herdr-app do {args[0]} failed: {reply.get('error') if isinstance(reply, dict) else r.stderr}", 4)
    return reply


def require_app():
    r = tool(["herdr-app", "status"])
    if r.returncode != 0:
        raise Refused("fleet: open the Herdr app first (herdr-app status failed)", 4)


def operator():
    cfg_dir = os.environ.get("ROOMS_CONFIG_DIR") or os.path.expanduser("~/.config/rooms")
    try:
        with open(os.path.join(cfg_dir, "config.json")) as fh:
            return str(json.load(fh).get("operator") or "cesar")
    except (OSError, ValueError):
        return "cesar"


# ---------- roster ----------

def roster_dir():
    return os.environ.get("APP_FLEET_ROSTER") or os.path.join(plugin_root(), "roster")


def persona(name):
    """A persona file: frontmatter {name, model, effort, description} and the body."""
    path = os.path.join(roster_dir(), "personas", f"{name}.md")
    try:
        with open(path) as fh:
            text = fh.read()
    except FileNotFoundError:
        raise Refused(f"fleet: no persona {name!r} in {roster_dir()}", 3)
    meta, body = {}, text
    if text.startswith("---\n"):
        head, _, body = text[4:].partition("\n---\n")
        for line in head.splitlines():
            k, _, v = line.partition(":")
            if k.strip():
                meta[k.strip()] = v.strip()
    return {"name": meta.get("name", name), "model": meta.get("model", ""), "effort": meta.get("effort", ""),
            "description": meta.get("description", ""), "body": body.strip() + "\n"}


def templates():
    with open(os.path.join(roster_dir(), "templates.json")) as fh:
        return json.load(fh)


ROSTER_ARTIFACTS = ("problem", "problem-statement", "solution-options", "solution-recommendation", "solution-design",
                    "system-architecture", "build-spec", "architecture", "acceptance-results", "findings",
                    "validation-report")


def cmd_roster_check(a):
    problems = []
    try:
        tpl = templates()
    except (OSError, ValueError) as e:
        raise Refused(f"fleet: templates.json unreadable: {e}", 3)
    names = sorted({p for members in tpl.values() for p in members} | {"lead"})
    for n in names:
        try:
            p = persona(n)
        except Refused:
            problems.append(f"missing persona {n}")
            continue
        if not p["model"] or not p["effort"]:
            problems.append(f"persona {n} has no model or effort")
    required = ["norms.md", os.path.join("policy", "triage-rules.md")]
    required += [os.path.join("stages", f"{s}.md") for s in STAGES]
    required += [os.path.join("artifacts", f"{n}.md") for n in ROSTER_ARTIFACTS]
    for rel in required:
        if not os.path.exists(os.path.join(roster_dir(), rel)):
            problems.append(f"missing {rel}")
    if problems:
        raise Refused("fleet: roster problems: " + "; ".join(problems), 3)
    print(f"roster ok: {len(names)} personas, {len(tpl)} templates, {len(STAGES)} stages")


# ---------- composing a member ----------

MEMORY_CAP = 4096
REVIEW_BAR_PERSONAS = ("reviewer", "judge", "solution-reviewer", "architecture-reviewer", "system-verifier",
                       "security-reviewer")
TRIAGE_PERSONAS = ("security-reviewer", "lead")
VERIFY_PERSONAS = ("runner", "acceptance-tester")


def _read(path):
    try:
        with open(path) as fh:
            return fh.read()
    except OSError:
        return ""


def compose_member(run, member_id, persona_name, task, worktree=None, room_name=None, extra_allow=()):
    """Write the member's prompt and settings files; return their paths and the launch argv."""
    p = persona(persona_name)
    d = run_dir(run["run"])
    members = os.path.join(d, "members")
    os.makedirs(members, exist_ok=True)
    room_name = room_name or task
    brief = os.path.join(d, "briefs", f"{task}.md")
    report = os.path.join(d, "reports", f"{task}.md")
    parts = [p["body"], _read(os.path.join(roster_dir(), "norms.md"))]
    if persona_name in REVIEW_BAR_PERSONAS:
        parts.append(_read(os.path.join(roster_dir(), "policy", "review-bar.md")))
    if persona_name in TRIAGE_PERSONAS:
        parts.append(_read(os.path.join(roster_dir(), "policy", "triage-rules.md")))
    memory = _read(os.path.join(home(), "memory", persona_name, "MEMORY.md"))
    if memory:
        parts.append("## What earlier runs taught this role\n\n" + memory.encode()[:MEMORY_CAP].decode("utf-8", "ignore"))
    parts.append("\n".join([
        "## Who and where you are",
        "",
        f"- You are `{member_id}` ({persona_name}) in run `{run['run']}`.",
        f"- Your thread room: `{room_name}`. The stage channel: `{run['stage']}`.",
        f"- Your worktree: `{worktree or '(none)'}`. Work only there.",
        f"- Your brief: `{brief}`. Write your report to `{report}`.",
        f"- The lead is `lead`; the operator is `{operator()}`.",
        f"- Stage outputs: `{outputs_dir(run)}`.",
        *([f"- Stage procedures: `{roster_dir()}/stages/{run['stage']}.md` (the stage the run was at when you "
           "started); each other stage's file is beside it, `<stage>.md`. Read a stage's file whenever you enter it.",
           f"- The roster (`<roster>`): `{roster_dir()}`."] if persona_name == "lead" else []),
    ]))
    prompt_path = os.path.join(members, f"{member_id}.prompt.md")
    with open(prompt_path, "w") as fh:
        fh.write("\n\n".join(x.strip() for x in parts if x.strip()) + "\n")
    # Briefs and reports live in the run folder, outside the worktree: make it a working folder
    # and allow edits there, or an unattended member would stop at a permission prompt.
    # Absolute paths in permission rules take a double slash: a single one is relative to the settings file.
    dirs = [d]
    if persona_name == "curator":
        dirs.append(os.path.join(home(), "memory"))
    allow = ["Bash(room *)", *[f"Edit(/{x}/**)" for x in dirs], *extra_allow]
    if persona_name in VERIFY_PERSONAS:
        for k in ("verify", "teardown"):
            if run.get(k):
                allow += [f"Bash({run[k]})", f"Bash({run[k]} *)"]
    # Members run under hc, whose PATH is not the operator's (no nvm node, say): give them the run's.
    env = {"ROOM_ID": member_id, "ROOMS_ROOT": rooms_root(run), "APP_FLEET_RUN": run["run"], "APP_FLEET_HOME": home(),
           "PATH": member_path(run)}
    settings_path = os.path.join(members, f"{member_id}.settings.json")
    with open(settings_path, "w") as fh:
        json.dump({"env": env, "permissions": {"allow": allow, "additionalDirectories": dirs,
                                               "defaultMode": "acceptEdits"}}, fh, indent=1)
    first = (f"You are {member_id}. Read your brief at {brief} and the room {room_name} "
             f"(room read {room_name}), then begin.")
    session = str(uuid.uuid4())
    argv = ["env", *[f"{k}={v}" for k, v in env.items()], "claude", "--model", p["model"], "--effort", p["effort"],
            "--settings", settings_path, "--append-system-prompt-file", prompt_path, "--session-id", session, first]
    return {"prompt_path": prompt_path, "settings_path": settings_path, "argv": argv, "session": session}


def cmd_compose(a):
    run = load_run(a.run)
    json.dump(compose_member(run, a.member, a.persona, a.task), sys.stdout)
    print()


# ---------- git ----------

def git(repo, *args, check=True):
    return tool(["git", "-C", repo, *args], check=check)


def branch_exists(repo, branch):
    return git(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", check=False).returncode == 0


def wt_root(run):
    return os.path.join(run["repo"], ".worktrees", run["run"])


def integration_wt(run):
    return os.path.join(wt_root(run), "_integration")


def ensure_integration(run):
    """The run's integration branch and worktree, cut from the base the first time."""
    wt = integration_wt(run)
    if os.path.isdir(wt):
        return wt
    os.makedirs(wt_root(run), exist_ok=True)
    if branch_exists(run["repo"], run["integration"]):
        git(run["repo"], "worktree", "add", wt, run["integration"])
    else:
        git(run["repo"], "worktree", "add", "-b", run["integration"], wt, run["base"])
    return wt


# ---------- Herdr terminals ----------

TRUST_MSG = "trust this folder"
MAX_TASK = 21
# Templates whose threads work in a detached worktree of their own, at the base or the integration tip,
# and make no branch. Templates not listed keep a branch of their own (or an existing folder).
WORKTREE_MODE = {"solve": "base", "design-review": "base", "system": "base", "component": "base",
                 "accept": "tip", "sysverify": "tip", "security": "tip"}


def term_info(term):
    """`hc get <term>` as a dict ({} when hc can't say)."""
    r = tool(["hc", "get", term, "--json"])
    try:
        return json.loads(r.stdout or "{}") or {}
    except ValueError:
        return {}


def term_status(term):
    return term_info(term).get("status") or {}


def term_live(term):
    return bool(term) and term_info(term).get("state") == "live"


def clear_trust(term, timeout_s=None):
    """Answer Claude's trust prompt for a fresh worktree: Down, then Enter (Enter alone means No)."""
    deadline = time.time() + (timeout_s if timeout_s is not None else float(os.environ.get("APP_FLEET_TRUST_WAIT", "25")))
    while time.time() < deadline:
        st = term_status(term)
        if st.get("msg") == TRUST_MSG:
            tool(["hc", "keys", term, "down", "enter"])
            return True
        if st.get("state") in ("idle", "done", "working"):
            return False
        time.sleep(1)
    return False


def live_terminal_names():
    try:
        ts = json.loads(tool(["hc", "ls", "--json"]).stdout or "{}").get("terminals", [])
    except ValueError:
        ts = []
    return {t["name"] for t in ts if t.get("name") and t.get("state", "live") == "live"}


def lead_parent(run):
    """The terminal members nest under: the lead's recorded shell, else the lead's own terminal when
    the lead is the caller. Any other caller (a plain shell) is no parent: members under a terminal
    that is not an agent don't show in the agents list at all."""
    caller = os.environ.get("HC_TERMINAL_ID") if os.environ.get("ROOM_ID") == "lead" else None
    for term in (run.get("leadTerminal"), caller):
        if term_live(term):
            return term
    return None


def member_name(run, member_id, taken):
    """The member's terminal name (its agents-list row): its id, or <id>-<run> when that is taken."""
    for name in (member_id, f"{member_id}-{run['run']}"[:32]):
        if name not in taken:
            return name
    return None


def keep_visible(term):
    """Give a member with no live parent a tab of its own, so it never runs out of sight."""
    tool(["herdr-app", "do", "terminal.keep", "--terminal", term])


def start_member(run, task, folder, argv, mid, room_name, parent, taken):
    """`hc run` one member as a Herdr sub-agent of `parent` (or with a tab of its own); its address."""
    name = member_name(run, mid, taken)
    hc = ["hc", "run", "--json", "--bg", "--no-notify", "--outlive-parent",
          *(["--parent", parent] if parent else ["--no-parent"]),
          *(["--name", name] if name else []), "--cwd", folder,
          "--label", f"fleet.run={run['run']}", "--label", f"fleet.thread={task}",
          "--label", f"rooms.root={rooms_root(run)}", "--label", f"rooms.room={room_name}",
          "--label", f"rooms.id={mid}", "--", *argv]
    r = tool(hc)
    try:
        addr = json.loads(r.stdout or "{}").get("address") if r.returncode == 0 else None
    except ValueError:
        addr = None
    if not addr:
        raise Refused(f"fleet: could not start {mid}: {(r.stderr or r.stdout).strip()}", 4)
    taken.add(name)
    if not parent:
        keep_visible(addr)
    return addr


def fleet_path():
    return os.path.abspath(os.environ.get("APP_FLEET_CLI_PATH") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "fleet"))


def spawn_members(run, task, folder, composed, ids, room_name, made):
    """Start each member as a Herdr sub-agent: the first under the lead, the rest under the first
    (a reviewer nests under its builder). Records each terminal in `made` as it goes."""
    taken = live_terminal_names()
    lead = lead_parent(run)
    for i, (c, mid) in enumerate(zip(composed, ids)):
        parent = lead if i == 0 else made["terminals"][0]
        made["terminals"].append(start_member(run, task, folder, c["argv"], mid, room_name, parent, taken))
        if i == 0:
            clear_trust(made["terminals"][0])
    return list(made["terminals"])


# ---------- threads ----------

def open_threads(run):
    return [t for t, v in run.get("threads", {}).items() if v.get("state") == "open"]


def cmd_thread_open(a):
    run = load_run(a.run)
    task = check_name("task", a.task)
    # Member ids name terminals, which Herdr caps at 32 characters: <task>-<persona> for most
    # templates, the bare task (judge-<task>) for a judge.
    personas = templates().get(a.template) or []
    limit = 32 if a.template == "judge" else min(MAX_TASK, 32 - max((len(p) + 1 for p in personas), default=0))
    if len(task) > limit:
        raise Refused(f"fleet: task names are at most {limit} characters ({task!r} has {len(task)})", 2)
    reserved = set(RESERVED_TASKS) | set(STAGES) | {run["stage"], "rooms", operator()}
    if (task in reserved or (task.startswith("verify-w") and a.template != "verify")
            or (task.startswith("judge-") and a.template != "judge")):
        raise Refused(f"fleet: {task!r} is a reserved name (stage, operator, verify-w*, judge-*)", 2)
    tpl = templates()
    if a.template not in tpl:
        raise Refused(f"fleet: unknown template {a.template!r}; known: {', '.join(tpl)}", 2)
    if task in run["threads"]:
        raise Refused(f"fleet: a thread named {task!r} already exists in run {run['run']}", 3)
    open_now = open_threads(run)
    if len(open_now) >= int(run.get("maxThreads", 4)):
        raise Refused(f"fleet: {len(open_now)} threads are open ({', '.join(open_now)}); maxThreads is {run['maxThreads']}", 3)
    if not os.path.isfile(a.brief):
        raise Refused(f"fleet: no brief at {a.brief}", 2)
    if a.from_ and a.from_ not in run["threads"]:
        raise Refused(f"fleet: no thread {a.from_!r} to branch from", 3)
    if a.template == "judge":  # judge-<task>: one judge, working in the disputed thread's worktree
        disputed = task[len("judge-"):] if task.startswith("judge-") else ""
        if disputed not in run["threads"]:
            raise Refused(f"fleet: a judge thread is named judge-<task> after an existing thread", 2)
        a.folder = run["threads"][disputed]["worktree"]
    require_app()
    made = {"worktree": None, "branch": None, "room": None, "terminals": []}
    try:
        open_thread(run, task, a.template, a.brief, a.from_, a.wave, made, folder=a.folder)
    except BaseException:
        undo_open(run, task, made)
        raise
    print(f"opened #{task} ({a.template}): {', '.join(run['threads'][task]['members'])}")


BRIEF_FIELDS = ("Goal", "Scope", "Interfaces and contracts", "Builds on", "Targeted test", "Done when", "Report",
                "Notes", "What broke")
ROOT_POST_MAX = 4000


def root_post(task, brief_text, member_ids, brief_path):
    """The thread's opening post, built from its brief: headline, Goal, Scope, Done when, brief path."""
    lines = brief_text.splitlines()
    headings = [l.lstrip("#").strip() for l in lines if re.match(r"#+\s", l)]
    title = next((l for l in lines if l.startswith("# ")), "")
    if re.match(rf"#\s+{re.escape(task)}:\s*\S", title):
        headline = title.split(":", 1)[1].strip()
    else:
        headline = headings[0] if headings else task
    fields, cur = {}, None
    label = re.compile(r"^(%s)(?:\s*\([^)]*\))?:\s*(.*)$" % "|".join(re.escape(f) for f in BRIEF_FIELDS))
    for l in lines:
        m = label.match(l)
        if m:
            cur = m.group(1)
            fields[cur] = [m.group(2)] if m.group(2) else []
        elif cur:
            fields[cur].append(l)
    fields = {k: "\n".join(v).strip() for k, v in fields.items()}
    head = f"{' '.join('@' + i for i in member_ids)} — **{headline}**"
    tail = f"Full brief: `{brief_path}`"
    body = []
    if fields.get("Goal"):
        body.append(f"**Goal:** {fields['Goal']}")
    if fields.get("Scope"):
        body.append(f"**Scope:** {fields['Scope']}")
    if fields.get("Done when"):
        body.append(f"**Done when:**\n{fields['Done when']}")
    post = "\n\n".join([head, "\n".join(body), tail] if body else [head, tail])
    if len(post.encode()) > ROOT_POST_MAX:
        post = f"{head}\n\n{tail}"
    return post


def open_thread(run, task, template, brief_src, from_task, wave, made, folder=None):
    personas = templates()[template]
    op = operator()
    ensure_integration(run)
    room_name = task
    mode = WORKTREE_MODE.get(template)
    if folder:  # verify and judge threads use an existing worktree and make no branch
        wt, branch = folder, None
    elif mode:  # a detached worktree at the base or the integration tip, no branch
        wt, branch = os.path.join(wt_root(run), task), None
        git(run["repo"], "worktree", "add", "--detach", wt, run["base"] if mode == "base" else run["integration"])
        made["worktree"] = wt
    else:
        wt = os.path.join(wt_root(run), task)
        branch = f"fleet/{run['run']}/{task}"
        start = run["threads"][from_task]["branch"] if from_task else run["integration"]
        git(run["repo"], "worktree", "add", "-b", branch, wt, start)
        made["worktree"], made["branch"] = wt, branch
    d = run_dir(run["run"])
    os.makedirs(os.path.join(d, "briefs"), exist_ok=True)
    os.makedirs(os.path.join(d, "reports"), exist_ok=True)
    dest = os.path.join(d, "briefs", f"{task}.md")
    if os.path.realpath(brief_src) != os.path.realpath(dest):  # the lead may write it there directly
        shutil.copyfile(brief_src, dest)
    ids = [task] if template == "judge" else [f"{task}-{p}" for p in personas]
    room(run, "create", run["stage"], "--member", f"{op}:operator")
    room(run, "create", room_name, *[x for i, p in zip(ids, personas) for x in ("--member", f"{i}:{p}")],
         "--member", f"{op}:operator")
    made["room"] = os.path.join(rooms_root(run), room_name)
    composed = [compose_member(run, i, p, task, worktree=wt, room_name=room_name) for i, p in zip(ids, personas)]
    terms = spawn_members(run, task, wt, composed, ids, room_name, made)
    sessions = {i: c["session"] for i, c in zip(ids, composed)}
    # Join the channel only once the members exist: an undo then has nothing to take back there.
    for i, p in zip(ids, personas):
        room(run, "join", run["stage"], i, "--role", p)
    with open(dest, encoding="utf-8") as f:
        brief_text = f.read()
    room(run, "post", room_name, "--as", "lead", "--link", dest, root_post(task, brief_text, ids, dest))
    run["threads"][task] = {"template": template, "room": room_name, "branch": branch, "worktree": wt,
                            "terminals": terms, "sessions": sessions, "members": ids, "state": "open", "wave": wave}
    if mode and not folder:
        run["threads"][task]["detached"] = True
    save_run(run)
    # Only now: a mention of a member with a resume command that hasn't checked in yet (the root
    # post above) would start `thread resume` for nothing.
    for mid in ids:
        resume = shlex.join([fleet_path(), "thread", "resume", run["run"], task, mid])
        end = shlex.join([fleet_path(), "thread", "end", run["run"], task, mid])
        room(run, "member", room_name, mid, "--session", sessions[mid], "--resume", resume, "--end", end)


def undo_open(run, task, made):
    for term in made.get("terminals", []):
        tool(["hc", "kill", term])
    if made.get("worktree"):
        git(run["repo"], "worktree", "remove", "--force", made["worktree"], check=False)
    if made.get("branch"):
        git(run["repo"], "branch", "-D", made["branch"], check=False)
    if made.get("room") and os.path.isdir(made["room"]):
        shutil.rmtree(made["room"], ignore_errors=True)
    run["threads"].pop(task, None)


def changes(wt, untracked=True):
    if not os.path.isdir(wt or ""):
        return ""
    args = ["status", "--porcelain"] + ([] if untracked else ["--untracked-files=no"])
    return git(wt, *args, check=False).stdout.strip()


def remove_if_done(run, t):
    """Remove a thread's worktree only when its branch is merged and nothing in it is uncommitted."""
    if t.get("detached") and not t.get("branch"):  # a detached thread: nothing to merge, keep uncommitted work
        wt = t.get("worktree") or ""
        if not os.path.isdir(wt):
            return ""
        if changes(wt):
            return f" (worktree kept: uncommitted changes in {wt})"
        git(run["repo"], "worktree", "remove", wt, check=False)
        return ""
    if not t.get("branch") or not os.path.isdir(t.get("worktree") or ""):
        return ""
    if not branch_exists(run["repo"], t["branch"]):
        # Resume recreated it detached from the integration branch after cleanup deleted the task
        # branch: remove it once nothing in it is uncommitted or newer than the integration branch.
        wt = t["worktree"]
        detached = not git(wt, "branch", "--show-current", check=False).stdout.strip()
        head_in = git(wt, "merge-base", "--is-ancestor", "HEAD", run["integration"], check=False).returncode == 0
        if detached and head_in and not changes(wt):
            git(run["repo"], "worktree", "remove", wt, check=False)
            return ""
        return f" (worktree kept: {wt} has work not in {run['integration']})"
    if not is_merged(run, t["branch"]):
        return f" (worktree kept: {t['branch']} is unmerged)"
    if changes(t["worktree"]):
        return f" (worktree kept: uncommitted changes in {t['worktree']})"
    git(run["repo"], "worktree", "remove", t["worktree"], check=False)
    return ""


def is_merged(run, branch):
    return git(run["repo"], "merge-base", "--is-ancestor", branch, run["integration"], check=False).returncode == 0


def end_member(run, task, t, mid):
    """End one member's live terminal and mark it gone, so its room shows it ended (not crashed)."""
    members = t.get("members", [])
    terms = t.get("terminals", [])
    idx = members.index(mid)
    term = terms[idx] if idx < len(terms) else None
    if term and term_live(term):
        tool(["hc", "kill", term])
    for rn in (t.get("room", task), run["stage"]):
        room(run, "presence", rn, mid, "gone", check=False)
    return term


def cmd_thread_end(a):
    run = load_run(a.run)
    t = run["threads"].get(a.task)
    if not t:
        raise Refused(f"fleet: no thread {a.task!r} in run {run['run']}", 3)
    if a.member not in t.get("members", []):
        raise Refused(f"fleet: no member {a.member!r} in thread {a.task!r}", 3)
    term = end_member(run, a.task, t, a.member)
    print(f"ended {a.member}" + (f" (terminal {term})" if term else ""))


def close_thread(run, task):
    t = run["threads"].get(task)
    if not t:
        raise Refused(f"fleet: no thread {task!r} in run {run['run']}", 3)
    for term in t.get("terminals", []):
        tool(["hc", "kill", term])  # a terminal that already ended is fine
    # Ended on purpose, not crashed: say so in every room they were in, so the lead's
    # silence check does not report them as gone quiet in the channel.
    for mid in t.get("members", []):
        for rn in (t.get("room", task), run["stage"]):
            room(run, "presence", rn, mid, "gone", check=False)
    # The room stays open: a post that mentions an ended member resumes it (`fleet thread resume`).
    if t.get("tab"):  # threads opened before members were sub-agents had a tab of their own
        tool(["herdr-app", "do", "tab.close", "--id", t["tab"], "--confirmed", "true"])
    note = remove_if_done(run, t)
    t["state"] = "closed"
    save_run(run)
    return note


def cmd_thread_close(a):
    run = load_run(a.run)
    note = close_thread(run, a.task)
    print(f"closed #{a.task}{note}")


RESUMED_MSG = ("You are {id}, resumed in room {room} after your thread closed. Answer what is addressed to you "
               "there (room read {room}). Don't restart or redo your task.")


def resume_member(run, task, mid):
    """Start a closed thread's member again in its own Claude session, in the folder it started in."""
    t = run["threads"].get(task)
    if not t:
        raise Refused(f"fleet: no thread {task!r} in run {run['run']}", 3)
    members = t.get("members", [])
    if mid not in members:
        raise Refused(f"fleet: no member {mid!r} in thread {task!r}", 3)
    session = (t.get("sessions") or {}).get(mid)
    if not session:
        raise Refused(f"fleet: thread {task!r} has no recorded session for {mid} (opened before sessions were kept)", 3)
    room_name = t.get("room", task)
    if os.path.exists(os.path.join(rooms_root(run), room_name, "archived")):
        raise Refused(f"fleet: room {room_name!r} is archived; nothing in it can be resumed", 3)
    terms = list(t.get("terminals", []))
    idx = members.index(mid)
    old = terms[idx] if idx < len(terms) else None
    if term_live(old):
        print(f"{mid} is still live in terminal {old}")
        return
    folder = t["worktree"]
    if not os.path.isdir(folder):
        git(run["repo"], "worktree", "prune", check=False)  # a folder deleted outside git
        if t.get("branch") and branch_exists(run["repo"], t["branch"]):  # the kept branch, at the same path
            git(run["repo"], "worktree", "add", folder, t["branch"])
        elif t.get("branch"):  # cleanup deleted the merged branch: its work is in the integration branch
            ensure_integration(run)
            git(run["repo"], "worktree", "add", "--detach", folder, run["integration"])
        else:  # verify and curate threads work in the integration worktree
            folder = ensure_integration(run)
    pname = templates()[t["template"]][idx]
    argv = compose_member(run, mid, pname, task, worktree=folder, room_name=room_name)["argv"][:-1]
    i = argv.index("--session-id")
    argv[i:i + 2] = ["--resume", session]
    argv.append(RESUMED_MSG.format(id=mid, room=room_name))
    parent = lead_parent(run)
    addr = start_member(run, task, folder, argv, mid, room_name, parent, live_terminal_names())
    clear_trust(addr)
    terms += [None] * (len(members) - len(terms))
    terms[idx] = addr
    t["terminals"] = terms
    save_run(run)
    print(f"resumed {mid} in terminal {addr} ({folder})")


def cmd_thread_resume(a):
    run = load_run(a.run)
    resume_member(run, a.task, a.member)


def cmd_cleanup(a):
    run = load_run(a.run)
    for task in open_threads(run):
        close_thread(run, task)
    for task, t in run["threads"].items():
        if t.get("state") == "closed":  # a member resumed after its thread closed is still running
            for mid in t.get("members", []):
                end_member(run, task, t, mid)
    for task, t in run["threads"].items():
        note = remove_if_done(run, t)  # also catches threads closed unmerged and merged later through a follow-up
        if t.get("branch") and branch_exists(run["repo"], t["branch"]) and is_merged(run, t["branch"]):
            if not os.path.isdir(t.get("worktree") or ""):
                git(run["repo"], "branch", "-D", t["branch"], check=False)  # merged into integration, checked above
        if note and t.get("detached"):
            print(f"#{task}{note}")
    if a.all:
        if os.path.isdir(integration_wt(run)):
            git(run["repo"], "worktree", "remove", "--force", integration_wt(run), check=False)
        if run.get("space"):
            tool(["herdr-app", "do", "space.close", "--id", run["space"], "--confirmed", "true"])
        run["space"], run["leadTab"], run["roomsTab"], run["leadTerminal"] = None, None, None, None
        save_run(run)
    git(run["repo"], "worktree", "prune", check=False)
    print(f"cleaned up run {run['run']}; {run['integration']} is kept for you")


def cmd_merge(a):
    run = load_run(a.run)
    t = run["threads"].get(a.task)
    if not t or not t.get("branch"):
        raise Refused(f"fleet: no thread {a.task!r} with a branch to merge", 3)
    wt = ensure_integration(run)
    if git(wt, "symbolic-ref", "-q", "HEAD", check=False).stdout.strip() != f"refs/heads/{run['integration']}":
        raise Refused(f"fleet: the integration worktree {wt} is not on {run['integration']}; check it out first", 3)
    # Untracked files (test caches like __pycache__) don't block a merge; edits to tracked files do.
    if changes(wt, untracked=False):
        raise Refused(f"fleet: the integration worktree {wt} has uncommitted changes; clean it first", 3)
    if changes(t["worktree"], untracked=False):
        raise Refused(f"fleet: {t['worktree']} has uncommitted changes; the builder must commit before done", 3)
    warn = []
    if changes(t["worktree"]):
        warn.append("untracked files in the thread worktree were not merged")
    if git(run["repo"], "rev-list", "--count", f"{run['integration']}..{t['branch']}").stdout.strip() == "0":
        warn.append(f"{t['branch']} adds no commits")
    r = git(wt, "merge", "--no-ff", "-m", f"fleet: merge {a.task}", t["branch"], check=False)
    if r.returncode != 0:
        conflicted = git(wt, "diff", "--name-only", "--diff-filter=U", check=False).stdout.split()
        git(wt, "merge", "--abort", check=False)
        raise Refused(f"fleet: merging {t['branch']} conflicts in: {', '.join(conflicted) or '(see git)'}; "
                      f"open a fix thread with --from {a.task}", 3)
    head = git(wt, "rev-parse", "--short", "HEAD").stdout.strip()
    print(f"merged {t['branch']} into {run['integration']} at {head}" + (f" (warning: {'; '.join(warn)})" if warn else ""))


VERIFY_BRIEF = """# Verify wave {wave}

Run the full suite once on the merged tree in your worktree (the integration worktree).

1. Run: `{verify}`
2. Whatever the result, run the teardown so no simulator or container is left behind: `{teardown}`
3. Write what ran and what failed to your report.
4. Post the result:
   - all green: `room post {task} --kind done "@lead done: wave {wave} verified — report: <path>"`
   - anything failed: `room post {task} "@lead wave {wave} failed: <the failing tests, one line each> — report: <path>"`

Do not fix anything yourself. The lead opens fix threads from your report.
"""


CURATE_BRIEF = """# {task}: what run {run} taught each role

Read what this run did and keep the lessons that would change how a future member of each role works.

Sources (run directory `{rundir}`):
{sources}

Memory files: write only these, and your report. Every future member of that role reads its file;
only the first 4 KB reaches them, so keep each short and the most useful lessons first.
{memory}

These files are the only place lessons live: never edit the persona files in the roster, and never
touch the repo, its branches or your worktree.

Candidate lessons from the lead (confirm each against the sources; drop what doesn't hold, add what you find):
{notes}

Report: `reports/{task}.md` in the run directory, as your persona describes. Then post:
`room post {task} --kind done "@lead done: memory curated — <n> added, <m> merged, <k> removed — report: <path>"`
"""


def cmd_curate(a):
    """Write the curate brief from the run itself (its logs, reports and roles) and open the thread."""
    run = load_run(a.run)
    d = run_dir(run["run"])
    task, n = "curate", 1
    while task in run["threads"]:
        n += 1
        task = f"curate-{n}"
    sources = [f"- `rooms/{run['stage']}/log.jsonl` (the stage channel)"]
    roles = ["lead"]
    for name, t in run["threads"].items():
        sources.append(f"- `rooms/{t.get('room', name)}/log.jsonl`")
        reports = os.path.join(d, "reports")
        for f in sorted(os.listdir(reports)) if os.path.isdir(reports) else []:
            if f == f"{name}.md" or f.startswith(f"{name}."):
                sources.append(f"- `reports/{f}`")
        for p in templates().get(t.get("template"), []):
            if p not in roles:
                roles.append(p)
    memory = "\n".join(f"- `{os.path.join(home(), 'memory', p, 'MEMORY.md')}` ({p})" for p in roles)
    notes = "\n".join(f"- {x}" for x in (a.note or [])) or "- (none)"
    tmp = os.path.join(d, f".{task}.brief.md")
    with open(tmp, "w") as fh:
        fh.write(CURATE_BRIEF.format(task=task, run=run["run"], rundir=d, sources="\n".join(sources), memory=memory, notes=notes))
    a2 = argparse.Namespace(run=a.run, task=task, template="curate", brief=tmp, from_=None, wave=None,
                            folder=ensure_integration(run))
    try:
        cmd_thread_open(a2)
    finally:
        os.remove(tmp)


def cmd_try(a):
    """Run the run's `try` command in the integration worktree: the merged work, live, before it merges."""
    run = load_run(a.run)
    if not run.get("try"):
        raise Refused("fleet: no try command for this run; set it with `fleet config <run> try \"<cmd>\"`", 3)
    folder = ensure_integration(run)
    r = subprocess.run(run["try"], shell=True, cwd=folder)
    if r.returncode != 0:
        raise Refused(f"fleet: try failed (exit {r.returncode}): {run['try']}", 4)
    print(f"tried run {run['run']}: `{run['try']}` in {folder}")


def cmd_verify(a):
    run = load_run(a.run)
    if not run.get("verify"):
        raise Refused("fleet: no verify command for this run; set it with `fleet config <run> verify \"<cmd>\"`", 3)
    task, n = f"verify-w{a.wave}", 1
    while task in run["threads"]:  # verifying a wave again after fixes
        n += 1
        task = f"verify-w{a.wave}-{n}"
    tmp = os.path.join(run_dir(run["run"]), f".{task}.brief.md")
    with open(tmp, "w") as fh:
        fh.write(VERIFY_BRIEF.format(wave=a.wave, verify=run["verify"], teardown=run.get("teardown") or "true", task=task))
    a2 = argparse.Namespace(run=a.run, task=task, template="verify", brief=tmp, from_=None, wave=a.wave,
                            folder=ensure_integration(run))
    try:
        cmd_thread_open(a2)
    finally:
        os.remove(tmp)


# ---------- the lead ----------

def exclude_worktrees(repo):
    common = git(repo, "rev-parse", "--git-common-dir").stdout.strip()
    common = common if os.path.isabs(common) else os.path.join(repo, common)
    path = os.path.join(common, "info", "exclude")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    lines = _read(path).splitlines()
    if ".worktrees/" not in lines:
        with open(path, "a") as fh:
            fh.write(("" if not lines or _read(path).endswith("\n") else "\n") + ".worktrees/\n")


def space_tabs(run):
    """(space alive, ids of its tabs) from what the Herdr window shows now."""
    try:
        spaces = json.loads(tool(["herdr-app", "ls"]).stdout or "{}").get("spaces", [])
    except ValueError:
        spaces = []
    space = next((s for s in spaces if s.get("id") == run.get("space")), None)
    return bool(space), {t.get("id") for t in (space or {}).get("tabs", [])}


def open_rooms_tab(run):
    """A `rooms` tab beside the lead showing only this run's rooms: the way back to a thread window.
    A failure (the rooms mod not installed) is a warning, not a reason to stop the run."""
    if not run.get("space"):
        return
    r = tool(["herdr-app", "do", "tab.new", "--name", "rooms", "--space", run["space"], "--mod", "rooms",
              "--props", json.dumps({"root": rooms_root(run)}), "--focus", "false"])
    try:
        reply = json.loads(r.stdout or "{}") if r.returncode == 0 else {}
    except ValueError:
        reply = {}
    run["roomsTab"] = reply.get("tab")
    if not run["roomsTab"]:
        print("fleet: warning: could not open the rooms tab (is the rooms Herdr mod installed? `room herdr-install`)",
              file=sys.stderr)


def ensure_rooms_tab(run):
    _, tabs = space_tabs(run)
    if run.get("roomsTab") not in tabs:
        open_rooms_tab(run)
    save_run(run)


def resume_message(run):
    msg = (f"You are the lead of run {run['run']}, resuming. Run `fleet status {run['run']}` and "
           f"`room read {run['stage']}` first, then carry on.")
    live = [f"{k}: {', '.join(t.get('members', []))}" for k, t in run["threads"].items() if t.get("state") == "open"]
    if live:
        msg += " Open threads and their member ids (mention exactly these): " + "; ".join(live) + "."
    return msg


def lead_command(run, first_message, resume=False):
    """The lead's claude argv: resume its recorded session when asked and one exists, else a new one."""
    c = compose_member(run, "lead", "lead", "lead", worktree=run["repo"], room_name=run["stage"],
                       extra_allow=("Bash(fleet *)", "Bash(git *)"))
    argv = c["argv"][:-3]  # drop the member's own --session-id <uuid> and first message
    if resume and run.get("leadSession"):
        argv += ["--resume", run["leadSession"]]
    else:
        run["leadSession"] = str(uuid.uuid4())
        argv += ["--session-id", run["leadSession"]]
    return argv + [first_message]


def shell_hosted(argv):
    """Run argv inside a login shell that stays when it exits: the terminal (the parent the
    members nest under) outlives a lead crash, and the lead can be restarted in it."""
    sh = os.environ.get("SHELL") or "/bin/zsh"
    return [sh, "-lc", f"{shlex.join(argv)}; exec {shlex.quote(sh)} -l"]


def lead_running(run):
    """Claude is in front in the lead's terminal. Herdr wraps the argv in its own shell, so after a
    crash the agent status can linger while a nested shell is in front: trust the foreground."""
    info = term_info(run["leadTerminal"]) if run.get("leadTerminal") else {}
    if info.get("state") != "live":
        return False
    fg = ((info.get("foreground") or {}).get("argv") or [""])[0]
    if fg:
        return os.path.basename(fg) == "claude"
    return bool((info.get("status") or {}).get("app"))


def launch_lead(run, first_message, resume=False):
    argv = shell_hosted(lead_command(run, first_message, resume))
    if run.get("space"):
        reply = herdr("tab.new", "--name", "lead", "--space", run["space"], "--folder", run["repo"], "--argv", json.dumps(argv))
    else:
        reply = herdr("space.new", "--name", run["run"], "--folder", run["repo"], "--tab", "lead", "--argv", json.dumps(argv))
        run["space"] = reply.get("space")
    run["leadTab"], run["leadTerminal"] = reply.get("tab"), reply.get("terminal")
    clear_trust(reply["terminal"])
    save_run(run)


def rescue_orphans(run):
    """Give a tab to each live member of an open thread whose parent terminal has ended (a crashed
    lead shell, a crashed builder): a member with a dead parent drops out of the agents list."""
    rescued = []
    for t in run["threads"].values():
        if t.get("state") != "open":
            continue
        for term in t.get("terminals", []):
            info = term_info(term)
            parent = info.get("parent")
            if info.get("state") == "live" and parent and not term_live(parent):
                keep_visible(term)
                rescued.append(term)
    return rescued


def restart_lead_in_shell(run, first_message):
    """Type the resume command into the lead's live shell; the member tree stays attached to it.
    `hc send` from inside another hc terminal tags the text with its sender, which a shell can't parse."""
    env = {k: v for k, v in os.environ.items() if k not in ("HC_TERMINAL_ID", "HC_SCOPE")}
    # The session belongs to the repo folder: start there whatever folder the shell was left in.
    line = f"cd {shlex.quote(run['repo'])} && {shlex.join(lead_command(run, first_message, resume=True))}"
    r = tool(["hc", "send", run["leadTerminal"], line], env=env)
    if r.returncode != 0:
        raise Refused(f"fleet: could not restart the lead in {run['leadTerminal']}: {(r.stderr or r.stdout).strip()}", 4)
    save_run(run)


def cmd_lead(a):
    name = check_name("run", a.run)
    path = os.path.join(run_dir(name), "run.json")
    if os.path.exists(path):  # resume: never reset rooms or threads
        run = load_run(name)
        require_app()
        if not run.get("path"):  # a run from before members got the operator's PATH
            run["path"] = os.environ.get("PATH")
            save_run(run)
        os.makedirs(outputs_dir(run), exist_ok=True)
        space_alive, tabs = space_tabs(run)
        tab_alive = bool(run.get("leadTab")) and run["leadTab"] in tabs
        msg = resume_message(run)
        if lead_running(run) or (tab_alive and not run.get("leadTerminal")):  # never start a second lead
            rescue_orphans(run)
            ensure_rooms_tab(run)
            if tab_alive:
                herdr("tab.select", "--id", run["leadTab"])
                print(f"run {name}'s lead is still running: switched to its tab")
            else:
                print(f"run {name}'s lead is still running in terminal {run['leadTerminal']}")
            return
        if tab_alive and term_live(run["leadTerminal"]):  # Claude ended, its shell is still there
            restart_lead_in_shell(run, msg)
            rescue_orphans(run)
            ensure_rooms_tab(run)
            herdr("tab.select", "--id", run["leadTab"])
            print(f"resumed run {name} in its lead tab; the members are still under it")
            return
        if tab_alive:  # the tab outlived its terminal: don't leave a dead lead tab beside the new one
            tool(["herdr-app", "do", "tab.close", "--id", run["leadTab"], "--confirmed", "true"])
        if not space_alive:
            run["space"], run["roomsTab"] = None, None
        launch_lead(run, msg, resume=True)
        # The old lead's shell is gone: members that hung off it get tabs (the rest nest under them).
        rescue_orphans(run)
        ensure_rooms_tab(run)
        print(f"resumed run {name}: switch to its lead tab")
        return
    given = [k for k, v in (("problem", a.problem), ("problemFile", a.problem_file),
                            ("solutionDesign", a.solution_design), ("architecture", a.architecture)) if v is not None]
    if not a.repo or not (len(given) == 1 or given == ["solutionDesign", "architecture"]):
        raise Refused("fleet: a new run needs --repo and one of --problem, --problem-file, --solution-design, "
                      "--architecture (or --architecture with --solution-design)", 2)
    start = "architecture+solutionDesign" if len(given) == 2 else ("problem" if given[0] == "problemFile" else given[0])
    stages = STAGES_BY_INPUT[start]
    if a.stop_after is not None and a.stop_after not in stages:
        raise Refused(f"fleet: --stop-after {a.stop_after!r} is not a stage of this run ({', '.join(stages)})", 2)
    repo = os.path.realpath(a.repo)
    if tool(["git", "-C", repo, "rev-parse", "--is-inside-work-tree"]).returncode != 0:
        raise Refused(f"fleet: {repo} is not a git work tree", 3)
    sources = {}  # input -> the file to copy into outputs/ (None: --problem text)
    for key, value, label in (("problem", a.problem_file, "problem"), ("solutionDesign", a.solution_design, "solution design"),
                              ("architecture", a.architecture, "architecture")):
        if value is not None:
            src = os.path.realpath(value)
            if not os.path.isfile(src):
                raise Refused(f"fleet: no {label} file at {src}", 2)
            sources[key] = src
    if a.problem is not None:
        sources["problem"] = None
    arch = sources.get("architecture")
    require_app()
    base = a.base or git(repo, "branch", "--show-current").stdout.strip()
    if not base:
        raise Refused(f"fleet: {repo} is on a detached HEAD; pass --base <branch>", 3)
    run = {"run": name, "repo": repo, "stages": stages, "stage": stages[0], "stopAfter": a.stop_after, "base": base, "integration": f"fleet/{name}/integration",
           "space": None, "leadTab": None, "roomsTab": None, "leadTerminal": None, "leadSession": None, "maxThreads": 4, "verify": a.verify, "teardown": a.teardown,
           "try": a.try_, "path": os.environ.get("PATH"),
           "architecture": arch, "inputs": {}, "threads": {}}
    try:
        save_run(run)
        os.makedirs(rooms_root(run), exist_ok=True)
        for sub in ("briefs", "reports", "outputs"):  # the lead writes briefs before any thread opens
            os.makedirs(os.path.join(run_dir(name), sub), exist_ok=True)
        # Copy the inputs in, so the run never depends on the originals staying put.
        for key, src in sources.items():
            dest = os.path.join(outputs_dir(run), INPUT_FILES[key])
            if src is None:
                with open(dest, "w") as fh:
                    fh.write(a.problem)
            else:
                shutil.copyfile(src, dest)
            run["inputs"][key] = dest
        save_run(run)
        exclude_worktrees(repo)
        room(run, "create", run["stage"], "--member", f"{operator()}:operator")
        room(run, "join", run["stage"], "lead", "--role", "lead", "--watch-all")
        if start == "architecture":
            first = f"You are the lead of run {name}. Read the architecture at {arch}, then plan the waves."
        else:
            first = (f"You are the lead of run {name}. Its first stage is {run['stage']}. Read the stage procedure at "
                     f"{roster_dir()}/stages/{run['stage']}.md and the input at "
                     f"{run['inputs'][STAGE_INPUT[run['stage']]]}, then begin.")
        launch_lead(run, first)
        open_rooms_tab(run)
        save_run(run)
    except BaseException:
        if run.get("space"):
            tool(["herdr-app", "do", "space.close", "--id", run["space"], "--confirmed", "true"])
        shutil.rmtree(run_dir(name), ignore_errors=True)
        raise
    print(f"started run {name}: switch to the lead tab in the {name} space")


def cmd_setup(a):
    """Run at the start of the operator's Claude sessions: link fleet for a plugin-cache install, and
    repoint a link into an older cached version. A link into a checkout (a dev install) and anything
    that isn't a symlink are never touched."""
    target = os.path.realpath(os.environ.get("APP_FLEET_CLI_PATH") or os.path.join(os.path.dirname(__file__), "fleet"))
    bindir = os.environ.get("APP_FLEET_BIN_DIR") or os.path.expanduser("~/.local/bin")
    os.makedirs(bindir, exist_ok=True)
    link = os.path.join(bindir, "fleet")
    note = "fleet: already set up"
    if not os.path.lexists(link):
        os.symlink(target, link)
        note = f"linked {link}"
    elif os.path.islink(link) and os.readlink(link) != target and "/plugins/cache/" in os.readlink(link):
        os.remove(link)
        os.symlink(target, link)
        note = f"relinked {link} to this version"
    if not a.quiet:
        print(note)


def cmd_install(a):
    target = os.path.realpath(os.environ.get("APP_FLEET_CLI_PATH") or os.path.join(os.path.dirname(__file__), "fleet"))
    bindir = os.environ.get("APP_FLEET_BIN_DIR") or os.path.expanduser("~/.local/bin")
    os.makedirs(bindir, exist_ok=True)
    link = os.path.join(bindir, "fleet")
    if os.path.lexists(link) and not os.path.islink(link):
        raise Refused(f"fleet: {link} exists and is not a symlink; move it away or set APP_FLEET_BIN_DIR", 2)
    if os.path.islink(link) and os.path.realpath(link) != target:
        os.remove(link)
    if not os.path.lexists(link):
        os.symlink(target, link)
    print(target)


# ---------- commands ----------

def cmd_stage(a):
    """Enter the run's next stage: its channel, with the lead watching everything there."""
    run = load_run(a.run)
    stages = run_stages(run)
    if a.stage not in stages:
        raise Refused(f"fleet: {a.stage!r} is not a stage of run {run['run']} ({', '.join(stages)})", 2)
    current = run.get("stage", "execution")
    if current in stages and stages.index(a.stage) < stages.index(current):
        raise Refused(f"fleet: run {run['run']} is already at stage {current}; stages never go backwards", 2)
    room(run, "create", a.stage, "--member", f"{operator()}:operator")
    room(run, "join", a.stage, "lead", "--role", "lead", "--watch-all")
    run["stage"] = a.stage
    save_run(run)
    print(f"stage {a.stage}: channel #{a.stage}")


def cmd_config(a):
    run = load_run(a.run)
    if a.key not in CONFIG_KEYS:
        raise Refused(f"fleet: unknown setting {a.key!r}; settable: {', '.join(CONFIG_KEYS)}", 2)
    try:
        run[a.key] = CONFIG_KEYS[a.key](a.value)
    except ValueError:
        raise Refused(f"fleet: {a.key} needs a {CONFIG_KEYS[a.key].__name__}", 2)
    save_run(run)


def thread_rows(run):
    rows = []
    for task, t in run.get("threads", {}).items():
        members = []
        for mid in t.get("members", []):
            r = room(run, "presence-get", t.get("room", task), mid, check=False)
            try:
                state = json.loads(r.stdout or "{}").get("state", "?")
            except ValueError:
                state = "?"
            members.append({"id": mid, "state": state})
        log = os.path.join(rooms_root(run), t.get("room", task), "log.jsonl")
        msgs = sum(1 for line in _read(log).splitlines() if line.strip())
        rows.append({"task": task, "template": t.get("template"), "state": t.get("state"), "members": members, "messages": msgs})
    return rows


def cmd_status(a):
    run = load_run(a.run)
    rows = thread_rows(run)
    if a.json:
        json.dump({**run, "threadRows": rows}, sys.stdout)
        print()
        return
    print(f"run {run['run']}  repo {run['repo']}  integration {run['integration']}  max {run['maxThreads']} threads")
    print(f"  verify: {run.get('verify') or '(not set)'}  teardown: {run.get('teardown') or '(not set)'}"
          f"  try: {run.get('try') or '(not set)'}")
    line = " > ".join(f"[{x}]" if x == run.get("stage") else x for x in run_stages(run))
    print(f"  stages: {line}   stop after: {run.get('stopAfter') or 'none'}")
    try:
        files = sorted(os.listdir(outputs_dir(run)))
    except OSError:
        files = []
    print(f"  outputs: {', '.join(files) or '(none)'}")
    for w in operator_waiting(run):
        print(f"  waiting on {operator()}: {waiting_line(w)}")
    if not rows:
        print("  no threads yet")
    for r in rows:
        people = ", ".join(f"{m['id']} {m['state']}" for m in r["members"])
        print(f"  #{r['task']:<20} {r['template']:<9} {r['state']:<7} {r['messages']:>3} msgs  {people}")


def operator_waiting(run):
    """Questions to the operator nobody has answered, across the run's rooms (`room waiting`)."""
    if not os.path.isdir(rooms_root(run)):
        return []
    r = room(run, "waiting", "--json", check=False)
    try:
        return json.loads(r.stdout or "[]") if r.returncode == 0 else []
    except ValueError:
        return []


def waiting_line(w):
    first = (w["text"].strip().splitlines() or [""])[0]
    more = f" ({w['asks']} asks)" if w.get("asks", 1) > 1 else ""
    return f"#{w['room']} {w['from']} {str(w['ts'])[:19]}: {first}{more}"


def last_post_age(run):
    """Seconds since the newest post in any room of the run, or None with no rooms yet."""
    newest = None
    root = rooms_root(run)
    for name in (os.listdir(root) if os.path.isdir(root) else []):
        log = os.path.join(root, name, "log.jsonl")
        if os.path.isfile(log):
            newest = max(newest or 0, os.path.getmtime(log))
    return None if newest is None else time.time() - newest


def cmd_wait(a):
    """Block until the run needs the operator (exit 0) or nothing has been posted for --stall minutes (exit 4).
    For a session driving a run for the operator: it reads the rooms' state each time, so it can't miss an ask."""
    run = load_run(a.run)
    op = operator()
    while True:
        rows = operator_waiting(run)
        if rows:
            print(f"waiting on {op}:")
            for w in rows:
                print("  " + waiting_line(w))
            print(f"answer in the room: room post <room> --as {op} \"@<asker> ...\" (ROOMS_ROOT={rooms_root(run)})")
            return
        age = last_post_age(run)
        if age is not None and age > a.stall * 60:
            raise Refused(f"fleet: no post in any room of run {run['run']} for {int(age // 60)} min, and nothing "
                          f"waits on {op}: see fleet status {run['run']}", 4)
        time.sleep(a.poll)


# ---------- entry ----------

def parser():
    p = argparse.ArgumentParser(prog="fleet", description="Run the fleet on the Herdr app, talking in rooms.")
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("config", help="change a run setting (maxThreads, verify, teardown, try)")
    c.add_argument("run")
    c.add_argument("key")
    c.add_argument("value")
    c.set_defaults(fn=cmd_config, locks=True)

    s = sub.add_parser("status", help="threads, members and their states")
    s.add_argument("run")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_status)

    r = sub.add_parser("roster", help="roster tools")
    rs = r.add_subparsers(dest="roster_cmd", required=True)
    rc = rs.add_parser("check", help="every template persona exists with a model and effort")
    rc.set_defaults(fn=cmd_roster_check)

    co = sub.add_parser("_compose")  # for tests: compose one member and print the result
    co.add_argument("run")
    co.add_argument("member")
    co.add_argument("persona")
    co.add_argument("task")
    co.set_defaults(fn=cmd_compose)

    th = sub.add_parser("thread", help="open or close a thread")
    ths = th.add_subparsers(dest="thread_cmd", required=True)
    to = ths.add_parser("open", help="open a thread: worktree, room, members, brief")
    to.add_argument("run")
    to.add_argument("task")
    to.add_argument("--template", required=True)
    to.add_argument("--brief", required=True)
    to.add_argument("--from", dest="from_", metavar="task")
    to.add_argument("--wave", type=int)
    to.set_defaults(fn=cmd_thread_open, folder=None, locks=True)
    te = ths.add_parser("end", help="end one member's live terminal (a member resumed by a mention)")
    te.add_argument("run")
    te.add_argument("task")
    te.add_argument("member")
    te.set_defaults(fn=cmd_thread_end, locks=True)

    tc = ths.add_parser("close", help="end its terminals, remove a merged worktree (the room stays open)")
    tc.add_argument("run")
    tc.add_argument("task")
    tc.set_defaults(fn=cmd_thread_close, locks=True)
    tr_ = ths.add_parser("resume", help="start a closed thread's member again in its own session")
    tr_.add_argument("run")
    tr_.add_argument("task")
    tr_.add_argument("member")
    tr_.set_defaults(fn=cmd_thread_resume, locks=True)

    cl = sub.add_parser("cleanup", help="close every thread; --all also removes the integration worktree and space")
    cl.add_argument("run")
    cl.add_argument("--all", action="store_true")
    cl.set_defaults(fn=cmd_cleanup, locks=True)

    mg = sub.add_parser("merge", help="merge a thread's branch into the run's integration branch")
    mg.add_argument("run")
    mg.add_argument("task")
    mg.set_defaults(fn=cmd_merge, locks=True)

    vf = sub.add_parser("verify", help="open a verify thread for a wave on the integration worktree")
    vf.add_argument("run")
    vf.add_argument("wave", type=int)
    vf.set_defaults(fn=cmd_verify, locks=True)

    cu = sub.add_parser("curate", help="open the stage's curate thread with a brief written from the run")
    cu.add_argument("run")
    cu.add_argument("--note", action="append", metavar="lesson", help="a candidate lesson for the curator (repeatable)")
    cu.set_defaults(fn=cmd_curate, locks=True)

    tr = sub.add_parser("try", help="run the run's try command in the integration worktree")
    tr.add_argument("run")
    tr.set_defaults(fn=cmd_try, locks=True)

    ld = sub.add_parser("lead", help="start a run and its lead (or resume an existing run's lead)")
    ld.add_argument("run")
    ld.add_argument("--repo")
    ld.add_argument("--architecture")
    ld.add_argument("--problem", metavar="TEXT")
    ld.add_argument("--problem-file", metavar="F")
    ld.add_argument("--solution-design", metavar="F")
    ld.add_argument("--stop-after", metavar="STAGE")
    ld.add_argument("--base")
    ld.add_argument("--verify")
    ld.add_argument("--teardown")
    ld.add_argument("--try", dest="try_", metavar="CMD", help="how the operator tries the merged work live (fleet try)")
    ld.set_defaults(fn=cmd_lead, locks=True)

    wt = sub.add_parser("wait", help="block until the run needs the operator (exit 0) or stalls (exit 4)")
    wt.add_argument("run")
    wt.add_argument("--stall", type=float, default=15, metavar="MIN", help="minutes with no post that count as a stall")
    wt.add_argument("--poll", type=float, default=30, metavar="SEC")
    wt.set_defaults(fn=cmd_wait)

    sg = sub.add_parser("stage", help="enter the run's next stage: its channel, the lead watching it")
    sg.add_argument("run")
    sg.add_argument("stage")
    sg.set_defaults(fn=cmd_stage, locks=True)

    se = sub.add_parser("setup", help="link fleet for a plugin install (leaves a dev link alone)")
    se.add_argument("--quiet", action="store_true")
    se.set_defaults(fn=cmd_setup)

    ins = sub.add_parser("install", help="put fleet on PATH (~/.local/bin)")
    ins.set_defaults(fn=cmd_install)
    return p


def main(argv):
    a = parser().parse_args(argv)
    try:
        if getattr(a, "locks", False):
            with run_lock(a.run):
                a.fn(a)
        else:
            a.fn(a)
    except Refused as e:
        print(str(e), file=sys.stderr)
        return e.code
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
