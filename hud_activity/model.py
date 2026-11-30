"""Pure projection of normalized activity observations."""
from dataclasses import dataclass

STALE_SECONDS = 15 * 60
OBSERVATIONS = ("skill_invoked", "instruction_loaded", "skill_read")
TERMINAL = ("turn_ended", "session_ended")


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


def project_events(events, now):
    sessions = {}
    seen = set()
    for event in sorted(dict.fromkeys(events), key=lambda e: (e.at, e.kind in TERMINAL)):
        stable = replay_key(event)
        if stable in seen:
            continue
        if stable:
            seen.add(stable)
        key = event.provider, event.session
        state = sessions.setdefault(key, {
            "provider": event.provider, "session": event.session, "state": "unknown",
            "at": event.at, "subagents": set(), "tools": {}, "recent": [], "turn": "",
            "tool_kind": "", "prev_turns": set(), "approval": "",
        })
        if _observe(state, event):
            state["at"] = event.at
    result = []
    for state in sorted(sessions.values(), key=lambda s: s["at"], reverse=True):
        state.pop("turn")
        state.pop("prev_turns")
        state.pop("approval")
        subagents = state.pop("subagents")
        tools = state.pop("tools")
        stale = state["state"] != "session_ended" and now - state["at"] > STALE_SECONDS
        if stale:
            state["state"] = "unknown"
        if stale or state["state"] not in ("tool_started", "tool_requested", "approval_requested"):
            state["tool_kind"] = ""
        state["children"] = 0 if stale else len(subagents)
        state["tools"] = 0 if stale else len(tools)
        result.append(state)
    return result


def _observe(state, event):
    kind = event.kind
    current = state["state"]
    same_turn = not event.turn or not state["turn"] or event.turn == state["turn"]
    if kind in OBSERVATIONS:
        entry = {"kind": kind, "at": event.at, "subject": event.subject}
        state["recent"].insert(0, entry)
        del state["recent"][8:]
        return current != "session_ended" and same_turn
    if current == "session_ended" and kind != "session_started":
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
