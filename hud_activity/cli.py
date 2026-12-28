"""Hook input and opt-in command line entry points."""
import json
import os
from pathlib import Path
import shlex
import shutil
import sqlite3
import sys
import time
import copy

from .adapters import HOOKS, PROVIDERS, find_project, normalize, project_key, stage_error
from .local import local_path
from .model import project_events
from .store import Store

INPUT_LIMIT = 512 * 1024
FAILURES = (OSError, ValueError, RuntimeError, sqlite3.Error)
STAGE_REQUEST = ('Agent HUD: before you start working, and whenever your stage changes, run: '
                 'agent-hud stage set <stage> --task "<task title>" (stage: one word, max 20 chars, '
                 'e.g. plan, implement, test, review; task: a short title, max 40 chars, not a sentence). '
                 'In a long stage you may add --progress N (0-100) when you know it. '
                 'While you wait on subagents you started, declare that as a stage too (e.g. wait). '
                 'Run it as its own command.')
PROMPT_REQUEST = ('Agent HUD: if this request starts new work or changes your stage, '
                  'run agent-hud stage set <stage> --task "<task title>" first, as its own command.')
# Hook events whose output the provider adds to the model context.
CONTEXT = {("claude", "SessionStart"): STAGE_REQUEST, ("codex", "SessionStart"): STAGE_REQUEST,
           ("claude", "SubagentStart"): STAGE_REQUEST,
           ("claude", "UserPromptSubmit"): PROMPT_REQUEST, ("codex", "UserPromptSubmit"): PROMPT_REQUEST}


def _sessions(home, project):
    now, store, key = time.time(), Store(home), project_key(project)
    store.rekey(project, key)
    enabled, events, stages, places = store.read(key, now)
    return enabled, project_events(events, now, stages, places)


def read_board(home, project, roots, sessions_reader=None):
    """Every session of the project kept in the store (24 h), with its reads and tool calls, for the worktree view."""
    board = {"title": "Worktrees", "project_dir": project, "registered": project in roots,
             "providers": PROVIDERS, "enabled": [], "sessions": [], "unavailable": False}
    if board["registered"]:
        try:
            enabled, sessions = copy.deepcopy((sessions_reader or _sessions)(home, project))
            for session in sessions:
                del session["recent"]
            board.update(enabled=enabled, sessions=[s for s in sessions if s["provider"] in PROVIDERS])
        except FAILURES:
            board["unavailable"] = True
    return board


def read_panel(home, project, roots, sessions_reader=None):
    panel = {"title": "Activity", "project_dir": project, "registered": project in roots,
             "providers": PROVIDERS, "enabled": [], "sessions": [], "unavailable": False}
    if panel["registered"]:
        try:
            enabled, sessions = copy.deepcopy((sessions_reader or _sessions)(home, project))
            providers = {provider: [] for provider in PROVIDERS}
            timeline = []
            for session in sessions:
                provider = session["provider"]
                if provider not in providers:
                    continue
                del session["observations"], session["tool_times"]
                timeline.extend(dict(observation, provider=provider) for observation in session.pop("recent"))
                if len(providers[provider]) < 4:
                    providers[provider].append(session)
            panel.update(enabled=enabled,
                         sessions=[session for rows in providers.values() for session in rows],
                         timeline=sorted(timeline, key=lambda event: event["at"], reverse=True)[:16])
        except FAILURES:
            panel["unavailable"] = True
    return panel


def connection_commands(launcher, project):
    return {
        provider: {
            "enable": shlex.join([*launcher, "activity", "hooks", provider]) + "\n"
                      + shlex.join([*launcher, "activity", "enable", provider, project]),
            "disable": shlex.join([*launcher, "activity", "disable", provider, project]),
        }
        for provider in PROVIDERS
    }


def hook_plan(provider, launcher):
    if provider == "pi":
        extension = str(Path(__file__).with_name("pi.ts"))
        config = "AGENT_HUD_ACTIVITY_LAUNCHER=" + json.dumps(launcher)
        return {"extension": extension, "command": shlex.join(["env", config, "pi", "-e", extension])}
    hooks = {}
    for name in HOOKS[provider]:
        arguments = [*launcher, "activity", "ingest", provider, name]
        hook = {"type": "command", "command": shlex.join(arguments)}
        agy = provider == "agy"
        if agy:
            hook["timeout"] = 2
            # Keep the provider's neutral decision if this executable is unavailable.
            neutral = '{"decision":"allow"}' if name in ("Stop", "PreToolUse") else '{}'
            hook["command"] += " 2>/dev/null || printf '%s\\n' " + shlex.quote(neutral)
        if agy and name in ("PreToolUse", "PostToolUse"):
            hooks[name] = [{"matcher": "*", "hooks": [hook]}]
        else:
            hooks[name] = [hook] if agy else [{"hooks": [hook]}]
    return {"agent-hud-activity": hooks} if provider == "agy" else {"hooks": hooks}


def ingest(args, home):
    # Invoked before server startup, even when the dashboard is stopped.
    if len(args) not in (1, 2) or args[0] not in PROVIDERS:
        return 0
    neutral = None
    if args[0] == "agy" and len(args) == 2:
        neutral = '{"decision":"allow"}' if args[1] in ("Stop", "PreToolUse") else '{}'
    try:
        store = Store(home)
        if os.environ.get("CLAUDE_HUD_DISABLE") == "1" or not store.path.is_file():
            return 0
        with (Path(home) / "projects.json").open() as registrations:
            roots = json.load(registrations)
        if not isinstance(roots, dict):
            return 0
        data = sys.stdin.buffer.read(INPUT_LIMIT + 1)
        if len(data) <= INPUT_LIMIT:
            payload = json.loads(data)
            events = normalize(args[0], payload, roots, time.time(), args[1] if len(args) == 2 else None)
            if events:
                store.append(events)
                name = args[1] if len(args) == 2 else payload.get("hook_event_name")
                context = CONTEXT.get((args[0], name))
                if (context and store.is_enabled(events[0].project, args[0])
                        and shutil.which("agent-hud") is not None):
                    print(json.dumps({"hookSpecificOutput": {"hookEventName": name,
                                                             "additionalContext": context}}))
    except FAILURES:
        pass
    finally:
        if neutral is not None:
            print(neutral)
    # Observers never decide hook policy; the only provider-visible content is the fixed stage request above.
    return 0


def stage(args):
    """`agent-hud stage set STAGE --task TASK [--progress N]`; the PreToolUse hook records it, this only validates."""
    if (len(args) not in (4, 6) or args[0] != "set" or args[2] != "--task"
            or (len(args) == 6 and args[4] != "--progress")):
        print("usage: agent-hud stage set STAGE --task TASK [--progress 0-100]", file=sys.stderr)
        return 2
    error = stage_error(args[1], args[3], args[5] if len(args) == 6 else None)
    if error:
        print("agent-hud: " + error, file=sys.stderr)
        return 2
    print("stage: " + args[1])
    return 0


def run(args, home, roots, launcher):
    if len(args) == 2 and args[0] == "hooks" and args[1] in PROVIDERS:
        print(json.dumps(hook_plan(args[1], launcher), indent=2))
        return 0
    if len(args) in (2, 3) and args[0] in ("enable", "disable") and args[1] in PROVIDERS:
        try:
            target = local_path(args[2] if len(args) == 3 else ".")
            project = find_project(roots, [target]) if target else None
            if project is None or target != local_path(project):
                print("agent-hud: select a registered project root", file=sys.stderr)
                return 2
            store, key = Store(home), project_key(project)
            store.rekey(project, key)
            store.set_enabled(key, args[1], args[0] == "enable")
            return 0
        except FAILURES:
            print("agent-hud: activity settings unavailable", file=sys.stderr)
            return 1
    print("agent-hud activity enable|disable PROVIDER [PROJECT]\n"
          "agent-hud activity hooks PROVIDER", file=sys.stderr)
    return 2
