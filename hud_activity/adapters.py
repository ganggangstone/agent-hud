"""Translate provider observations into a bounded, content-free event stream."""
import hashlib
import os
from pathlib import Path
import re
import shlex

from .local import local_path
from .model import Event, Place, Stage

PROVIDERS = {"codex": "Codex", "claude": "Claude Code", "agy": "Antigravity CLI", "pi": "Pi"}
_COMMON = {
    "SessionStart": "session_started",
    "UserPromptSubmit": "working",
    "PreToolUse": "tool_started",
    "PostToolUse": "tool_finished",
    "PermissionRequest": "approval_requested",
    "Stop": "turn_ended",
    "SessionEnd": "session_ended",
}
HOOKS = {
    "codex": _COMMON,
    "claude": dict(_COMMON, PostToolUseFailure="tool_finished",
                   SubagentStart="child_started", SubagentStop="child_finished",
                   InstructionsLoaded="instruction_loaded", UserPromptExpansion="skill_invoked"),
    "agy": {"SessionStart": "session_started", "PreInvocation": "model_started",
            "PostInvocation": "model_finished", "PreToolUse": "tool_requested",
            "PostToolUse": "tool_finished", "Stop": "turn_ended"},
    "pi": {"session_start": "session_started", "agent_start": "working",
           "tool_execution_start": "tool_started", "tool_execution_end": "tool_finished",
           "agent_settled": "turn_ended", "session_shutdown": "session_ended"},
}
_ID = re.compile(r"[A-Za-z0-9_.:/-]{1,128}")
TOOL_NAMES = {
    "bash": "shell", "run_command": "shell", "read": "read", "view_file": "read",
    "edit": "edit", "write": "edit", "apply_patch": "edit", "glob": "search",
    "grep": "search", "websearch": "search", "skill": "skill",
    "agent": "agent", "task": "agent",
}
_NAME = re.compile(r"[a-zA-Z0-9_-]{1,80}(?::[a-zA-Z0-9_-]{1,80})?")


_STAGE = re.compile(r"[\w.-]{1,20}")
_TASK = re.compile(r"[\w ./:#()·,-]{1,40}")


def stage_error(stage, task, progress=None):
    """Return why a stage declaration is rejected, or "" when it may be stored; progress is the raw text or None."""
    if progress is not None and not (progress.isascii() and progress.isdigit() and int(progress) <= 100):
        return "progress must be a whole number from 0 to 100"
    if not isinstance(stage, str) or not _STAGE.fullmatch(stage):
        return "stage must be 1-20 letters, digits, '-', '_' or '.'"
    if not isinstance(task, str) or not _TASK.fullmatch(task) or task.strip() != task:
        return "task must be 1-40 letters, digits, spaces or -_./:#()·, characters"
    if task.endswith((".", "?", "!", "다", "요")):
        return "task must be a short title, not a sentence"
    return ""


def _operator(text):
    """Whether the shell would read part of text as an operator, substitution or expansion, not as plain words."""
    quote, escaped = "", False
    for char in text:
        if escaped:
            escaped = False
        elif quote == "'":
            quote = "" if char == "'" else quote
        elif char == "\\":
            escaped = True
        elif quote == '"':
            if char in "`$":
                return True
            quote = "" if char == '"' else quote
        elif char in "'\"":
            quote = char
        elif char in ";&|<>()`$":
            return True
    return False


def _shell_words(line):
    """Split one line like the shell: an unquoted # that starts a word comments out the rest; a # inside a word does not.

    A line that joins commands, redirects or substitutes is rejected with ValueError: its words are not one command's arguments."""
    # shlex's own comments=True also cuts at a # inside a word, which the shell keeps.
    lexer = shlex.shlex(line, posix=True)
    lexer.whitespace_split, lexer.commenters = True, ""
    words = []
    while not line[lexer.instream.tell():].lstrip().startswith("#"):
        word = lexer.get_token()
        if word is None:
            break
        words.append(word)
    if _operator(line[:lexer.instream.tell()]):
        raise ValueError("not a single command")
    return words


def _declared_stage(payload):
    inputs = payload.get("tool_input")
    command = inputs.get("command") if isinstance(inputs, dict) else None
    if payload.get("tool_name") != "Bash" or not isinstance(command, str) or "agent-hud" not in command:
        return None
    if "\n" in command or "\r" in command:  # shlex reads a newline as a space; the shell runs two commands
        return None
    try:
        words = _shell_words(command)
    except ValueError:
        return None
    # The hook records exactly what `agent-hud stage set` accepts, so a rejected command leaves no stage behind.
    progress = words[7] if len(words) == 8 and words[6] == "--progress" else None
    if (len(words) in (6, 8) and (len(words) == 6 or progress is not None)
            and os.path.basename(words[0]) == "agent-hud" and words[1:3] == ["stage", "set"]
            and words[4] == "--task" and not stage_error(words[3], words[5], progress)):
        return words[3], words[5], None if progress is None else int(progress)
    return None


def _id(value):
    if isinstance(value, str) and _ID.fullmatch(value):
        return hashlib.sha256(value.encode()).hexdigest()[:24]
    return ""


def _path(value):
    if not isinstance(value, str) or not value.startswith("/") or len(value) > 4096:
        return None
    path = local_path(value)
    return Path(path) if path else None


def find_project(roots, raw_paths):
    """Attribute to the nearest registered project; ambiguous workspaces are dropped."""
    projects = []
    for root in roots:
        path = _path(root)
        if path and path.is_dir() and path not in (Path("/"), _path(str(Path.home()))):
            projects.append((root, path))
    choices = set()
    for raw in raw_paths:
        path = _path(raw)
        if path is None:
            return None
        matches = [(root, dest) for root, dest in projects if dest == path or dest in path.parents]
        if matches:
            best = max(len(dest.parts) for _, dest in matches)
            choices.update(root for root, dest in matches if len(dest.parts) == best)
    return next(iter(choices)) if len(choices) == 1 else None


_BRANCH = re.compile(r"[^\s\x00-\x1f\x7f~^:?*\[\\]{1,100}")  # what git forbids or is unsafe to show


def _small(path):
    with open(path, "rb") as handle:
        data = handle.read(4097)
    if len(data) > 4096:
        raise OSError("oversized git metadata")
    return data.decode().strip()


def git_place(path):
    """Return (repo_root, worktree_root, branch) for a local path, reading git metadata files only."""
    try:
        current = local_path(path) if isinstance(path, str) and path.startswith("/") else None
        for _ in range(64):
            if current is None:
                return None
            dot = os.path.join(current, ".git")
            if os.path.isdir(dot):
                gitdir = dot
                break
            if os.path.isfile(dot):
                text = _small(dot)
                if not text.startswith("gitdir:"):
                    return None
                gitdir = local_path(os.path.join(current, text[7:].strip()))
                break
            parent = os.path.dirname(current)
            current = None if parent == current else parent
        else:
            return None
        if gitdir is None or not os.path.isdir(gitdir):
            return None
        common = gitdir
        if os.path.isfile(os.path.join(gitdir, "commondir")):
            common = local_path(os.path.join(gitdir, _small(os.path.join(gitdir, "commondir"))))
        if common and os.path.basename(common) == ".git":
            repo = os.path.dirname(common)
        elif common and common != gitdir:
            repo = common  # a linked worktree of a bare repository reports under the bare directory
        else:
            repo = current
        head = _small(os.path.join(gitdir, "HEAD"))
    except (OSError, UnicodeDecodeError):
        return None
    # A home or root repository (dotfiles) would swallow every unrelated project.
    if repo in ("/", os.path.expanduser("~"), local_path(os.path.expanduser("~"))):
        return None
    branch = head[16:] if head.startswith("ref: refs/heads/") else head[:7]
    return repo, current, branch if _BRANCH.fullmatch(branch) else ""


def project_key(root):
    """Store key of a registered root: the main checkout of its git repository, else the root itself."""
    place = git_place(root)
    return place[0] if place else root


def _inside(root, place):
    path = _path(root)
    return path is not None and any(path == Path(top) or Path(top) in path.parents for top in place[:2])


def _project_path(value, project):
    if not isinstance(value, str) or not value.startswith("/") or len(value) > 4096 or "\0" in value:
        return None
    path = Path(os.path.normpath(value))
    for root in (Path(project), _path(project)):
        if root is None:
            continue
        if root in path.parents:
            return path.relative_to(root)
    return None


def _instruction(value, project):
    rel = _project_path(value, project)
    if rel and rel.suffix.lower() == ".md" and len(str(rel)) <= 180:
        return str(rel)
    if value == str(Path.home() / ".claude" / "CLAUDE.md"):
        return "~/.claude/CLAUDE.md"
    return ""


def _skill_file(value, project):
    rel = _project_path(value, project)
    parts = rel.parts if rel else ()
    if (len(parts) == 4 and parts[:2] in ((".claude", "skills"), (".agents", "skills"))
            and parts[-1] == "SKILL.md" and _NAME.fullmatch(parts[-2])):
        return parts[-2]
    return ""


def _is_local_skill(project, skill):
    path = _path(str(Path(project) / ".claude" / "skills" / skill / "SKILL.md"))
    return path is not None and path.is_file()


def normalize(provider, payload, roots, now, explicit_event=None):
    if provider not in HOOKS or not isinstance(payload, dict):
        return []
    name = payload.get("hook_event_name")
    if explicit_event is not None:
        if name is not None and name != explicit_event:
            return []
        name = explicit_event
    if not isinstance(name, str):
        return []
    kind = HOOKS[provider].get(name)
    if not kind:
        return []
    if provider == "agy":
        paths = payload.get("workspacePaths")
        if not isinstance(paths, list) or len(paths) != 1:
            return []
        session = _id(payload.get("conversationId"))
        if name == "Stop" and payload.get("fullyIdle") is not True:
            return []
    else:
        paths = [payload.get("cwd")]
        session = _id(payload.get("session_id"))
    project = find_project(roots, paths)
    # Every worktree of a repository reports under the repository's main checkout.
    place = git_place(paths[0]) if session else None
    if place and (project or any(_inside(root, place) or local_path(project_key(root)) == place[0]
                                 for root in roots)):
        project = place[0]
    if not session or not project:
        return []
    files = place[1] if place else project  # instruction and skill paths are relative to the worktree
    session = _id(f"{provider}:{session}")
    turn = _id(payload.get("turn_id") or payload.get("prompt_id"))
    child = _id(payload.get("agent_id" if kind.startswith("child_") else "tool_use_id"))
    subject = ""
    tool_call = payload.get("toolCall") if provider == "agy" else None
    if provider == "agy":
        seq_name = {"model_started": "invocationNum", "model_finished": "invocationNum",
                    "turn_ended": "executionNum", "tool_requested": "stepIdx", "tool_finished": "stepIdx"}.get(kind)
        seq = payload.get(seq_name)
        if type(seq) is int and 0 <= seq < 10**12:
            child = _id(f"{seq_name}:{seq}")
    if kind in ("tool_started", "tool_requested", "approval_requested"):
        tool = tool_call.get("name") if isinstance(tool_call, dict) else payload.get("tool_name")
        if isinstance(tool, str):
            subject = TOOL_NAMES.get(tool.lower(), "")
    if kind == "child_started":
        agent_type = payload.get("agent_type")
        subject = agent_type if isinstance(agent_type, str) and _NAME.fullmatch(agent_type) else ""
    if kind == "instruction_loaded":
        subject = _instruction(payload.get("file_path"), files)
        if not subject:
            return []
    if name == "UserPromptExpansion":
        skill = payload.get("command_name")
        if not (payload.get("expansion_type") == "slash_command"
                and payload.get("command_source") == "projectSettings"
                and isinstance(skill, str) and _NAME.fullmatch(skill)
                and _is_local_skill(files, skill)):
            return []
        subject = skill
    event = Event(provider, project, session, kind, now, turn, child, subject)
    result = [event]
    if provider in ("claude", "codex") and name == "PreToolUse":
        declared = _declared_stage(payload)
        if declared:
            stage, task, progress = declared
            result.append(Stage(provider, project, session, _id(payload.get("agent_id")), stage, task, now,
                                _id(payload.get("tool_use_id")), progress))
    if (provider == "agy" and kind == "tool_finished" and not payload.get("error")
            and isinstance(tool_call, dict) and tool_call.get("name") == "view_file"):
        inputs = tool_call.get("args")
        if isinstance(inputs, dict) and inputs.get("IsSkillFile") is True:
            skill = _skill_file(inputs.get("AbsolutePath"), files)
            if skill:
                result.append(Event(provider, project, session, "skill_read", now, child=child, subject=skill))
    if provider == "claude" and kind == "tool_finished" and name == "PostToolUse":
        inputs = payload.get("tool_input")
        if isinstance(inputs, dict) and payload.get("tool_name") == "Skill":
            skill = inputs.get("skill")
            response = payload.get("tool_response")
            if (isinstance(response, dict) and response.get("success") is True
                    and isinstance(skill, str) and _NAME.fullmatch(skill)
                    and response.get("commandName") == skill):
                result.append(Event(provider, project, session, "skill_invoked", now, turn, child, skill))
        if isinstance(inputs, dict) and payload.get("tool_name") == "Read":
            skill = _skill_file(inputs.get("file_path"), files)
            if skill:
                result.append(Event(provider, project, session, "skill_read", now, turn, child, skill))
    if place:
        result.append(Place(provider, project, session, place[1], place[2], now))
    return result
