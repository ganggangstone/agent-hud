"""Hook input and opt-in command line entry points."""
import json
import os
from pathlib import Path
import shlex
import sqlite3
import sys
import time

from .adapters import HOOKS, PROVIDERS, find_project, normalize, stage_error
from .local import local_path
from .model import project_events
from .store import Store

INPUT_LIMIT = 512 * 1024
FAILURES = (OSError, ValueError, RuntimeError, sqlite3.Error)


def read_panel(home, project, roots):
    panel = {"title": "Activity", "project_dir": project, "registered": project in roots,
             "providers": PROVIDERS, "enabled": [], "sessions": [], "unavailable": False}
    if panel["registered"]:
        try:
            now = time.time()
            enabled, events, stages = Store(home).read(project, now)
            sessions = project_events(events, now, stages)
            providers = {provider: [] for provider in PROVIDERS}
            timeline = []
            for session in sessions:
                provider = session["provider"]
                if provider not in providers:
                    continue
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
            events = normalize(args[0], json.loads(data), roots, time.time(),
                               args[1] if len(args) == 2 else None)
            if events:
                store.append(events)
    except FAILURES:
        pass
    finally:
        if neutral is not None:
            print(neutral)
    # Observers never decide hook policy or return provider-visible content.
    return 0


def stage(args):
    """`agent-hud stage set STAGE --task TASK`; the PreToolUse hook records it, this only validates."""
    if len(args) != 4 or args[0] != "set" or args[2] != "--task":
        print("usage: agent-hud stage set STAGE --task TASK", file=sys.stderr)
        return 2
    error = stage_error(args[1], args[3])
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
            Store(home).set_enabled(project, args[1], args[0] == "enable")
            return 0
        except FAILURES:
            print("agent-hud: activity settings unavailable", file=sys.stderr)
            return 1
    print("agent-hud activity enable|disable PROVIDER [PROJECT]\n"
          "agent-hud activity hooks PROVIDER", file=sys.stderr)
    return 2
