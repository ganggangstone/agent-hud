"""Pure projection of normalized activity observations."""
from dataclasses import dataclass

STALE_SECONDS = 15 * 60
OBSERVATIONS = ("skill_invoked", "instruction_loaded", "skill_read")
TERMINAL = ("turn_ended", "session_ended")
TOOL_CALLS = ("tool_started", "tool_requested")


@dataclass(frozen=True)
class Event:
    provider: str
    project: str
    session: str
    kind: str
    at: float
    turn: str = ""
    child: str = ""
    subject: str = ""


@dataclass(frozen=True)
class Stage:
    """An agent's own declaration of its work stage; child is the hashed subagent id or ""."""
    provider: str
    project: str
    session: str
    child: str
    stage: str
    task: str
    at: float
    call: str = ""
    progress: int | None = None  # 0-100 when the agent declared it


@dataclass(frozen=True)
class Place:
    """The worktree folder and branch a session was last seen in."""
    provider: str
    project: str
    session: str
    worktree: str
    branch: str
    at: float


def replay_key(event):
    """Use only identifiers that distinguish deliveries of the same provider event."""
    if event.child and event.kind in ("tool_started", "tool_requested", "tool_finished", "child_started",
                                     "child_finished", "skill_invoked", "skill_read", "model_started",
                                     "model_finished", "turn_ended"):
        identity = event.child
    elif event.turn and event.kind in ("working", "turn_ended", "skill_invoked"):
        identity = event.turn
    else:
        return None
    return event.provider, event.project, event.session, event.kind, identity, event.subject


def project_events(events, now, stages=(), places=()):
    sessions = {}
    seen = set()
    for event in sorted(dict.fromkeys(events), key=lambda e: (e.at, e.kind in TERMINAL)):
        stable = replay_key(event)
        if stable in seen:
            continue
        if stable:
            seen.add(stable)
        key = event.provider, event.session
        state = sessions.get(key) or sessions.setdefault(key, _new_state(event.provider, event.session, event.at))
        if event.kind in OBSERVATIONS:
            state["observations"].append({"kind": event.kind, "at": event.at, "subject": event.subject})
        elif event.kind in TOOL_CALLS:
            state["tool_times"].append(event.at)
        if event.kind == "child_started" and event.child:
            state["subagent_map"].setdefault(event.child, {"child": event.child, "type": event.subject,
                                                           "start": event.at, "end": None})
        elif event.kind == "child_finished" and event.child in state["subagent_map"]:
            # A late stop after the session ended keeps the end the session gave it.
            if state["subagent_map"][event.child]["end"] is None:
                state["subagent_map"][event.child]["end"] = event.at
        elif event.kind == "session_ended":
            for sub in state["subagent_map"].values():
                if sub["end"] is None:
                    sub["end"] = event.at
        before = state["state"]
        if _observe(state, event):
            state["at"] = event.at
        if state["state"] != before:
            state["state_since"] = event.at
    declared = {}
    for stage in sorted(dict.fromkeys(stages), key=lambda s: s.at):
        declared.setdefault((stage.provider, stage.session), []).append(stage)
    for (provider, session), rows in declared.items():
        # Stage rows outlive the event cap, so a session may be known only from its declarations.
        if (provider, session) not in sessions:
            # Known only from declarations: its unknown state began with the first one, not the latest.
            sessions[provider, session] = dict(_new_state(provider, session, rows[-1].at), state_since=rows[0].at)
        state = sessions[provider, session]
        state["start"] = min(state["start"], rows[0].at)
    where = {(place.provider, place.session): place for place in sorted(places, key=lambda p: p.at)}
    result = []
    for state in sorted(sessions.values(), key=lambda s: s["at"], reverse=True):
        state.pop("turn")
        state.pop("prev_turns")
        state.pop("approval")
        subagents = state.pop("subagents")
        tools = state.pop("tools")
        stale = state["state"] != "session_ended" and now - state["at"] > STALE_SECONDS
        if stale and state["state"] != "unknown":
            state.update(state="unknown", state_since=state["at"])
        if stale or state["state"] not in ("tool_started", "tool_requested", "approval_requested"):
            state["tool_kind"] = ""
        state["children"] = 0 if stale else len(subagents)
        state["tools"] = 0 if stale else len(tools)
        rows = declared.get((state["provider"], state["session"]), [])
        # A declaration is activity too, so a closed trail never ends before its last stage began.
        last = max(state["at"], rows[-1].at) if rows else state["at"]
        _stage_fields(state, rows, last if stale or state["state"] == "session_ended" else None)
        place = where.get((state["provider"], state["session"]))
        state["worktree"], state["branch"] = (place.worktree, place.branch) if place else ("", "")
        result.append(state)
    return result


def _new_state(provider, session, at):
    return {"provider": provider, "session": session, "state": "unknown", "at": at, "start": at, "state_since": at,
            "subagents": set(), "tools": {}, "recent": [], "observations": [], "tool_times": [], "turn": "", "tool_kind": "", "prev_turns": set(), "approval": "",
            "subagent_map": {}}


def _trail(stages, end):
    trail = []
    for stage in stages:
        # 같은 단계라도 작업이 바뀌면 새 칸이다. 같은 칸의 다시 선언은 진행률만 마지막 값으로 바꾼다.
        if trail and (trail[-1]["stage"], trail[-1]["task"]) == (stage.stage, stage.task):
            trail[-1]["progress"] = stage.progress
            continue
        if trail:
            trail[-1]["end"] = stage.at
        trail.append({"stage": stage.stage, "task": stage.task, "start": stage.at, "end": None,
                      "progress": stage.progress})
    if trail and end is not None:
        trail[-1]["end"] = max(end, trail[-1]["start"])
    return trail


def _stage_fields(state, stages, closed_at):
    """Add the session's task, its stage trail, and each subagent's own trail."""
    own = [stage for stage in stages if not stage.child]
    state["task"] = own[-1].task if own else ""
    state["stages"] = _trail(own, closed_at)
    subagents = state.pop("subagent_map")
    # A subagent known only from its declarations has no stop event; it ends at its last declaration.
    started = set(subagents)
    for stage in stages:
        if stage.child and stage.child not in started:
            sub = subagents.setdefault(stage.child, {"child": stage.child, "type": "", "start": stage.at, "end": None})
            sub["end"] = stage.at
    for sub in subagents.values():
        if sub["end"] is None and closed_at is not None:
            sub["end"] = max(closed_at, sub["start"])
    state["subagent_list"] = []
    for sub in subagents.values():
        rows = [s for s in stages if s.child == sub["child"]]
        state["subagent_list"].append(dict(sub, task=rows[-1].task if rows else "", stages=_trail(rows, sub["end"])))


def _observe(state, event):
    kind = event.kind
    current = state["state"]
    same_turn = not event.turn or not state["turn"] or event.turn == state["turn"]
    if kind in OBSERVATIONS:
        entry = {"kind": kind, "at": event.at, "subject": event.subject}
        state["recent"].insert(0, entry)
        del state["recent"][8:]
        return current != "session_ended" and same_turn
    if current == "session_ended" and kind == "working" and not (
            event.turn and (event.turn == state["turn"] or event.turn in state["prev_turns"])):
        # A new prompt after the end is a resume under the same id; its start mark may be gone.
        state.update(state="unknown", turn="", subagents=set(), tools={}, prev_turns=set(), approval="")
        current = "unknown"
    elif current == "session_ended" and kind != "session_started":
        return False
    if kind == "session_started":
        if current not in ("unknown", "session_ended"):
            return False
        state.update(state=kind, turn="", subagents=set(), tools={}, prev_turns=set(), approval="")
        return True
    if kind in ("working", "model_started"):
        if event.turn and event.turn in state["prev_turns"]:
            return False
        if event.turn and event.turn == state["turn"] and kind == "working":
            return False
        if kind == "working" or not same_turn:
            if state["turn"] and state["turn"] != event.turn:
                state["prev_turns"].add(state["turn"])
            state.update(turn=event.turn, tools={}, approval="")
        state["state"] = kind
        return True
    if kind == "session_ended":
        state.update(state=kind, subagents=set(), tools={})
        return True
    if kind == "child_finished" and event.child in state["subagents"]:
        state["subagents"].remove(event.child)
        return True
    if not same_turn or current in TERMINAL:
        return False
    if kind == "turn_ended":
        state.update(state=kind, tools={})
        return True
    if kind in ("model_finished", "approval_requested"):
        state.update(state=kind, tool_kind=event.subject, approval=event.child)
        return True
    if kind == "child_started" and event.child:
        state["subagents"].add(event.child)
        return True
    if kind in ("tool_started", "tool_requested"):
        state["tools"][event.child] = event.subject
        if current != "approval_requested" or (state["approval"] and event.child == state["approval"]):
            state.update(state=kind, tool_kind=event.subject, approval="")
        if event.turn:
            state["turn"] = event.turn
        return True
    if kind == "tool_finished":
        finished = state["tools"].pop(event.child, None)
        if current == "approval_requested" and state["approval"]:
            if state["approval"] != event.child:
                return finished is not None
            current = "tool_started"
            state["approval"] = ""
        if finished is None and current in ("tool_started", "tool_requested") and state["tools"]:
            return False
        if current in ("tool_started", "tool_requested", "approval_requested"):
            remaining = state["tools"]
            state.update(state=current if remaining else ("model_finished" if event.provider == "agy" else "working"),
                         tool_kind=next(reversed(remaining.values())) if remaining else "")
        return True
    return False
