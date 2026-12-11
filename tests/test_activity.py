"""Isolated checks for provider activity, projection, and the installed CLI."""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from hud_activity.adapters import HOOKS, git_place, normalize, project_key
from hud_activity.cli import hook_plan, ingest, read_board, read_panel, run as activity_run, stage as stage_cli
from hud_activity.model import Event, Place, STALE_SECONDS, Stage, project_events
from hud_activity.store import Store


class Activity(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.project = self.home / "project's root"
        self.project.mkdir()
        self.roots = [str(self.project)]
        self.now = time.time()

    def event(self, kind, offset, **fields):
        return Event("codex", self.roots[0], "session", kind, self.now + offset, **fields)

    def payload(self, kind, **fields):
        return dict(hook_event_name=kind, session_id="secret-session-id", cwd=self.roots[0],
                    prompt="private prompt", transcript_path="/private/transcript", **fields)

    def test_projection_replay_parallel_and_stale(self):
        start = self.event("working", 1, turn="first")
        left = self.event("tool_started", 2, turn="first", child="left", subject="read")
        right = self.event("tool_started", 3, turn="first", child="right", subject="shell")
        completed = self.event("tool_finished", 4, turn="first", child="right")
        sub = self.event("child_started", 4, child="sub")
        state = project_events([completed, right, sub, left, start, left], self.now + 5)[0]
        self.assertEqual((state["state"], state["tools"], state["children"], state["tool_kind"]),
                         ("tool_started", 1, 1, "read"))
        duplicate = self.event("tool_started", 5, turn="first", child="right", subject="shell")
        state = project_events([start, left, right, completed, duplicate], self.now + 5)[0]
        self.assertEqual((state["tools"], state["at"]), (1, completed.at))
        next_turn = self.event("working", 6, turn="next")
        late_tool = self.event("tool_started", 8, turn="first", child="left")
        late_stop = self.event("turn_ended", 9, turn="first")
        events = [start, left, completed, next_turn, late_tool, late_stop]
        state = project_events(events, self.now + 10)[0]
        self.assertEqual((state["state"], state["at"]), ("working", next_turn.at))
        self.assertEqual(project_events(events, self.now + STALE_SECONDS + 10)[0]["state"], "unknown")
        ended = self.event("session_ended", 11)
        self.assertEqual(project_events([ended, *events], self.now + 12)[0]["state"], "session_ended")
        turn_end = self.event("turn_ended", 12, turn="first")
        sub_end = self.event("child_finished", 13, child="sub")
        state = project_events([start, sub, turn_end, sub_end], self.now + 14)[0]
        self.assertEqual((state["state"], state["children"], state["at"]),
                         ("turn_ended", 0, sub_end.at))

    def test_state_since_marks_when_the_state_value_began(self):
        start = self.event("working", 1, turn="t")
        first = self.event("tool_started", 2, turn="t", child="a")
        second = self.event("tool_started", 3, turn="t", child="b")
        state = project_events([start, first, second], self.now + 4)[0]
        self.assertEqual((state["state"], state["state_since"]), ("tool_started", first.at))
        ask = self.event("approval_requested", 5, turn="t", child="b")
        state = project_events([start, first, second, ask], self.now + 6)[0]
        self.assertEqual((state["state"], state["state_since"]), ("approval_requested", ask.at))
        stale = project_events([start, first, second, ask], self.now + STALE_SECONDS + 6)[0]
        self.assertEqual((stale["state"], stale["state_since"]), ("unknown", ask.at))
        redeclared = [self.stage("plan", 7, progress=10), self.stage("plan", 9, progress=50)]
        declared, = project_events([], self.now + 10, redeclared)
        self.assertEqual((declared["state_since"], declared["at"]), (self.now + 7, self.now + 9))
        declared, = project_events([], self.now + 9 + STALE_SECONDS + 1, redeclared)
        self.assertEqual((declared["state"], declared["state_since"]), ("unknown", self.now + 7))

    def test_state_matrix(self):
        """상태 판정 대조표: 공급자 × 상황마다 마지막에 보일 state. None 은 그 공급자에게 없는 상황이다."""
        roles = {
            "claude": dict(prompt="UserPromptSubmit", pre="PreToolUse", post="PostToolUse", ask="PermissionRequest",
                           stop="Stop", end="SessionEnd", sub="SubagentStart"),
            "codex": dict(prompt="UserPromptSubmit", pre="PreToolUse", post="PostToolUse", ask="PermissionRequest",
                          stop="Stop", end="SessionEnd"),
            "agy": dict(prompt="PreInvocation", pre="PreToolUse", post="PostToolUse", stop="Stop"),
            "pi": dict(prompt="agent_start", pre="tool_execution_start", post="tool_execution_end",
                       stop="agent_settled", end="session_shutdown"),
        }
        work, late = [("prompt", "A", ""), ("pre", "A", "t1")], [("prompt", "B", "")]
        table = {  # 상황: (훅 순서 (역할, 턴, 도구·하위 id), {공급자: 기대 state})
            "작업 중": (work, dict(claude="tool_started", codex="tool_started", agy="tool_requested", pi="tool_started")),
            # agy·pi: 어댑터에 승인 요청 훅이 없다(agy 는 PreToolUse 결정 훅, pi 확장 이벤트에도 없다).
            "승인 대기": ([*work, ("ask", "A", "t1")],
                       dict(claude="approval_requested", codex="approval_requested", agy=None, pi=None)),
            "턴 끝": ([*work, ("post", "A", "t1"), ("stop", "A", "")],
                     dict(claude="turn_ended", codex="turn_ended", agy="turn_ended", pi="turn_ended")),
            # agy: 세션 종료 훅이 없다.
            "세션 끝": ([("prompt", "A", ""), ("stop", "A", ""), ("end", "", "")],
                      dict(claude="session_ended", codex="session_ended", agy=None, pi="session_ended")),
            "15분 무응답": (work, dict(claude="unknown", codex="unknown", agy="unknown", pi="unknown")),
            # codex·agy·pi: 하위 에이전트 훅이 없다. claude 는 하위 에이전트의 도구가 끝나도 띄운 Agent 도구(t1)가 남는다.
            "하위 에이전트 중": ([*work, ("sub", "A", "a1"), ("pre", "A", "t2"), ("post", "A", "t2")],
                          dict(claude="tool_started", codex=None, agy=None, pi=None)),
            # 앞 턴의 도구 끝이 다음 턴 시작 뒤에 도착한다.
            "늦게 온 훅(도구 끝)": ([*work, *late, ("post", "A", "t1")],
                              dict(claude="working", codex="working", agy="model_started", pi="working")),
            # 앞 턴의 턴 끝이 다음 턴 시작 뒤에 도착한다. 턴 id 를 보내는 것은 claude·codex 뿐이다.
            # 버그 후보(지금 동작을 적어 둠): pi 는 working, agy 는 model_started 가 맞지만 턴을 구별할 id 가 없어
            # 늦은 턴 끝이 새 턴을 덮는다.
            "늦게 온 훅(턴 끝)": ([*work, *late, ("stop", "A", "")],
                             dict(claude="working", codex="working", agy="turn_ended", pi="turn_ended")),
            # agy: 세션 종료 훅이 없어 끝난 뒤 같은 id 로 다시 여는 일이 없다.
            "같은 id 재개": ([("prompt", "A", ""), ("stop", "A", ""), ("end", "", ""), ("prompt", "B", "")],
                         dict(claude="working", codex="working", agy=None, pi="working")),
        }
        for situation, (steps, expected) in table.items():
            for provider, want in expected.items():
                with self.subTest(situation=situation, provider=provider):
                    names = [roles[provider].get(role) for role, _, _ in steps]
                    self.assertEqual(want is None, None in names)  # 해당 없음은 훅이 없을 때만
                    if want is None:
                        continue
                    events = []
                    for offset, ((role, turn, child), name) in enumerate(zip(steps, names), 1):
                        if provider == "agy" and role in ("prompt", "stop"):
                            child = {"prompt": "invocation", "stop": "execution"}[role] + turn
                        events.append(Event(provider, self.roots[0], "s", HOOKS[provider][name], self.now + offset,
                                            turn if provider in ("claude", "codex") else "", child))
                    now = self.now + len(steps) + (STALE_SECONDS + 1 if situation == "15분 무응답" else 1)
                    self.assertEqual(project_events(events, now)[0]["state"], want)

    def test_provider_fixtures(self):
        skill = self.project / ".claude" / "skills" / "outline"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("private instructions")
        read = self.payload("PostToolUse", tool_name="Read",
                            tool_input={"file_path": str(skill / "SKILL.md"), "arg": "private data"})
        invoked = self.payload("PostToolUse", tool_name="Skill", tool_input={"skill": "outline"},
                               tool_response={"success": True, "commandName": "outline"})
        failed = dict(invoked, tool_response={"success": False, "commandName": "outline"})
        slash = self.payload("UserPromptExpansion", command_source="projectSettings",
                             expansion_type="slash_command", command_name="outline")
        instructions = self.payload("InstructionsLoaded", file_path=str(self.project / "CLAUDE.md"))
        for payload, expected in [(read, "skill_read"), (invoked, "skill_invoked"),
                                  (slash, "skill_invoked"), (instructions, "instruction_loaded"),
                                  (failed, "tool_finished")]:
            events = normalize("claude", payload, self.roots, self.now)
            self.assertEqual(events[-1].kind, expected)
            self.assertNotIn("private", repr(events).replace(self.roots[0], ""))
            self.assertNotIn("secret-session-id", repr(events))
        self.assertFalse(normalize("claude", dict(slash, command_name="other"), self.roots, self.now))
        codex = self.payload("PermissionRequest", tool_name="Bash", turn_id="turn",
                             tool_input={"command": "private command"})
        event, = normalize("codex", codex, self.roots, self.now)
        self.assertEqual((event.kind, event.subject), ("approval_requested", "shell"))
        self.assertEqual(normalize("pi", self.payload("agent_settled"), self.roots, self.now)[0].kind,
                         "turn_ended")
        agy = {"workspacePaths": self.roots, "conversationId": "fixture", "lastUserInput": "private"}
        self.assertEqual(normalize("agy", agy, self.roots, self.now, "PreInvocation")[0].kind,
                         "model_started")
        self.assertFalse(normalize("agy", agy, self.roots, self.now, "Stop"))
        self.assertTrue(normalize("agy", dict(agy, fullyIdle=True), self.roots, self.now, "Stop"))
        plan = hook_plan("agy", ["/fixture/no-observer"])["agent-hud-activity"]
        with subprocess.Popen(plan["PreToolUse"][0]["hooks"][0]["command"], shell=True,
                              stdout=subprocess.PIPE, text=True) as command:
            self.assertEqual(json.loads(command.communicate(timeout=3)[0]), {"decision": "allow"})
        outside = self.home / "outside"
        outside.symlink_to("/Volumes/should-not-be-inspected")
        self.assertFalse(normalize("codex", dict(codex, cwd=str(outside)), self.roots, self.now))
        nested = self.project / "nested"
        nested.mkdir()
        payload = dict(codex, cwd=str(nested))
        event, = normalize("codex", payload, [*self.roots, str(nested)], self.now)
        self.assertEqual(event.project, str(nested))

    def test_local_consent_and_bounds(self):
        store = Store(self.home)
        inactive = self.event("working", 0)
        store.append([inactive])
        self.assertFalse(store.path.exists())
        store.set_enabled(self.roots[0], "codex", True)
        store.append([inactive, inactive])
        self.assertEqual(len(store.read(self.roots[0], self.now)[1]), 1)
        first = self.event("working", -2, turn="first")
        replay = self.event("working", -1, turn="first")
        store.append([first, replay])
        self.assertEqual(len(store.read(self.roots[0], self.now)[1]), 2)
        with patch("hud_activity.store.MAX_EVENTS", 3):
            store.append([self.event("working", -10 + idx, turn=str(idx)) for idx in range(5)])
            self.assertEqual(len(store.read(self.roots[0], self.now)[1]), 3)
        self.assertEqual(store.directory.stat().st_mode & 0o777, 0o700)
        store.set_enabled(self.roots[0], "codex", False)
        self.assertEqual(store.read(self.roots[0], self.now), ([], [], [], []))
        store.path.write_text("corrupt DB")
        self.assertTrue(read_panel(self.home, self.roots[0], self.roots)["unavailable"])

    def stage(self, name, offset, child="", task="Fix login", call="", progress=None):
        return Stage("codex", self.roots[0], "session", child, name, task, self.now + offset, call, progress)

    def test_stage_declaration_and_subagent_trail(self):
        bash = lambda command, **ids: self.payload("PreToolUse", tool_name="Bash", tool_use_id="call",
                                                   tool_input={"command": command}, **ids)
        own = normalize("claude", bash("agent-hud stage set 구현 --task 'Fix login #12'"), self.roots, self.now)
        self.assertEqual(own[0].kind, "tool_started")
        self.assertEqual((own[1].stage, own[1].task, own[1].child), ("구현", "Fix login #12", ""))
        for rejected in ["agent-hud stage set plan --task '로그인을 고친다'", "agent-hud stage set plan",
                         "agent-hud stage set plan --task '" + "x" * 41 + "'",
                         "agent-hud stage set plan --task 'Fix login' && rm -rf x",
                         "agent-hud\nstage set plan --task Fix",
                         # Joined, redirected or substituted commands are not one declaration, whatever bash then runs.
                         'true;/opt/bin/agent-hud stage set plan --task "Check"', "agent-hud stage set plan --task Check|cat",
                         "agent-hud stage set plan --task Check>/dev/null", "(agent-hud stage set plan --task Check)",
                         "agent-hud stage set plan --task $(echo Check)", 'agent-hud stage set plan --task "$TASK"']:
            self.assertEqual(len(normalize("claude", bash(rejected), self.roots, self.now)), 1, rejected)
        start = self.payload("SubagentStart", agent_id="agent-1", agent_type="Explore")
        sub = normalize("claude", bash("/opt/bin/agent-hud stage set explore --task Find", agent_id="agent-1"),
                        self.roots, self.now + 2)[1]
        events = [*normalize("claude", start, self.roots, self.now + 1), own[0]]
        state = project_events(events, self.now + 3, [own[1], sub])[0]
        self.assertEqual(state["task"], "Fix login #12")
        child, = state["subagent_list"]
        self.assertEqual((child["type"], child["child"], child["task"], child["stages"]),
                         ("Explore", sub.child, "Find", [{"stage": "explore", "task": "Find", "start": self.now + 2, "end": None,
                                                           "progress": None}]))
        again = Stage(own[1].provider, own[1].project, own[1].session, "", "구현", "Other", self.now + 2, "")
        split = project_events(events, self.now + 3, [own[1], again])[0]["stages"]
        self.assertEqual([(s["stage"], s["task"], s["start"] - self.now) for s in split],
                         [("구현", "Fix login #12", 0), ("구현", "Other", 2)])
        stale, = project_events(events, self.now + STALE_SECONDS + 3, [own[1], sub])[0]["subagent_list"]
        orphan = Stage(sub.provider, sub.project, sub.session, "agent-2", "check", "Check", self.now + 2, "")
        only, = [c for c in project_events(events, self.now + 3, [own[1], orphan])[0]["subagent_list"] if c["child"] == "agent-2"]
        self.assertEqual(only["end"], self.now + 2)
        self.assertEqual((stale["end"], stale["stages"][0]["end"]), (self.now + 2, self.now + 2))

    def test_stage_progress_hook_matches_cli_and_updates_its_cell(self):
        bash = lambda command: self.payload("PreToolUse", tool_name="Bash", tool_use_id="call",
                                            tool_input={"command": command})
        base = "agent-hud stage set test --task 'Run suite'"
        for command, progress in [(base, None), (base + " --progress 0", 0), (base + " --progress 100", 100),
                                  (base + " --progress 40", 40), (base + " --progress 101", "rejected"),
                                  (base + " --progress -1", "rejected"), (base + " --progress 4.5", "rejected"),
                                  (base + " --progress", "rejected"), (base + " --progress ４", "rejected"),
                                  (base + " --pct 40", "rejected"),
                                  # An unquoted # starting a word is a shell comment; inside a word or quoted it is text.
                                  ("agent-hud stage set test --task #triage --progress 40", "rejected"),
                                  ("agent-hud stage set test --task '#triage' --progress 40", 40),
                                  ("agent-hud stage set test --task fix#12 --progress 40", 40),
                                  # Quoted operator characters are task text; after a comment they are ignored.
                                  ("agent-hud stage set test --task 'a;b' --progress 40", "rejected"),
                                  ("agent-hud stage set test --task Check --progress 40 # a;b", 40)]:
            events = normalize("claude", bash(command), self.roots, self.now)
            recorded = events[1].progress if len(events) > 1 else "rejected"
            # The shell, not shlex, decides what the CLI receives.
            argv = subprocess.run(["bash", "-c", "agent-hud() { printf '%s\\0' \"$@\"; }; " + command],
                                  capture_output=True, text=True, check=True).stdout.split("\0")[:-1]
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                accepted = stage_cli(argv[1:]) == 0
            self.assertEqual((recorded, accepted), (progress, progress != "rejected"), command)
        first, more, other = (self.stage("test", 1, progress=10), self.stage("test", 2, progress=60),
                              self.stage("review", 3))
        cells = project_events([self.event("working", 0)], self.now + 4, [first, more, other])[0]["stages"]
        self.assertEqual([(c["stage"], c["start"] - self.now, c["progress"]) for c in cells],
                         [("test", 1, 60), ("review", 3, None)])

    def test_stage_table_without_progress_column_is_migrated(self):
        store = Store(self.home)
        store.set_enabled(self.roots[0], "codex", True)
        with sqlite3.connect(store.path) as db:
            db.execute("DROP TABLE stages")
            db.execute("""CREATE TABLE stages(provider TEXT, project TEXT, session TEXT, child TEXT, stage TEXT,
                          task TEXT, at REAL, call TEXT, UNIQUE(provider, project, session, child, stage, task, at, call))""")
            db.execute("INSERT INTO stages VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       ("codex", self.roots[0], "session", "", "plan", "Fix login", self.now - 9, ""))
        self.assertEqual([s.progress for s in store.read(self.roots[0], self.now)[2]], [None])
        store.append([self.stage("test", -5, call="c", progress=30)])
        self.assertEqual([(s.stage, s.progress) for s in store.read(self.roots[0], self.now)[2]],
                         [("plan", None), ("test", 30)])

    def test_stage_trail_order_duplicates_and_stale(self):
        work = self.event("working", 0)
        later = self.stage("review", 20, task="Fix login 2")
        trail = [later, self.stage("plan", 10), self.stage("plan", 15), self.stage("plan", 10),
                 self.stage("ship", 30)]
        state = project_events([work], self.now + 31, trail)[0]
        self.assertEqual([(s["stage"], s["start"] - self.now, s["end"] and s["end"] - self.now)
                          for s in state["stages"]], [("plan", 10, 20), ("review", 20, 30), ("ship", 30, None)])
        self.assertEqual(state["task"], "Fix login")
        stale = project_events([work], self.now + STALE_SECONDS + 1, [self.stage("plan", 0)])[0]
        self.assertEqual(stale["stages"][-1]["end"], work.at)

    def test_stage_rows_outlive_event_cap(self):
        store = Store(self.home)
        store.set_enabled(self.roots[0], "codex", True)
        with sqlite3.connect(store.path) as db:
            db.execute("DROP TABLE stages")
        store.append([self.stage("plan", -20, call="c"), self.stage("plan", -19, call="c")])
        store.append([self.event("child_started", -15, child="agent-1"),
                      self.event("instruction_loaded", -14, subject="AGENTS.md")])
        with patch("hud_activity.store.MAX_EVENTS", 3):
            store.append([self.event("working", -10 + idx, turn=str(idx)) for idx in range(5)])
        _, events, stages, _ = store.read(self.roots[0], self.now)
        self.assertEqual((len(events), len(stages)), (5, 1))
        self.assertEqual([e.kind for e in events[:2]], ["child_started", "instruction_loaded"])
        other = Event("codex", self.roots[0], "other", "working", self.now)
        state, = [s for s in project_events([other], self.now, stages) if s["session"] == "session"]
        self.assertEqual((state["state"], state["at"], state["children"], state["recent"], state["stages"][0]["stage"]),
                         ("unknown", self.now - 20, 0, [], "plan"))
        store.set_enabled(self.roots[0], "codex", False)
        self.assertEqual(store.read(self.roots[0], self.now), ([], [], [], []))

    def test_board_keeps_every_session_and_its_reads(self):
        store = Store(self.home)
        store.set_enabled(self.roots[0], "codex", True)
        reads = [self.event("skill_read", -100 + idx, subject=f"s{idx}") for idx in range(10)]
        tools = [self.event("tool_started", -50, child="t1"), self.event("tool_requested", -40, child="t2")]
        others = [Event("codex", self.roots[0], f"other{idx}", "working", self.now - 5) for idx in range(5)]
        store.append([*reads, *tools, *others])
        board = read_board(self.home, self.roots[0], self.roots)
        self.assertEqual(len(board["sessions"]), 6)
        session, = [s for s in board["sessions"] if s["session"] == "session"]
        self.assertEqual([o["subject"] for o in session["observations"]], [f"s{idx}" for idx in range(10)])
        self.assertEqual((session["tool_times"], session["start"]), ([self.now - 50, self.now - 40], self.now - 100))
        panel = read_panel(self.home, self.roots[0], self.roots)
        self.assertEqual(len(panel["sessions"]), 4)
        self.assertNotIn("observations", panel["sessions"][0])

    def test_copied_install_cli_and_lock(self):
        install = self.home / "install"
        install.mkdir()
        shutil.copy(ROOT / "server.py", install)
        shutil.copytree(ROOT / "hud_activity", install / "hud_activity")
        (self.home / "projects.json").write_text(json.dumps({self.roots[0]: self.now}))
        env = dict(os.environ, AGENT_HUD_HOME=str(self.home), AGENT_HUD_NO_BROWSER="1", PATH="/usr/bin:/bin")

        def run(*args, payload=""):
            return subprocess.run([sys.executable, str(install / "server.py"), "activity", *args],
                                  env=env, input=payload, text=True, capture_output=True, timeout=3)

        self.assertEqual(run("enable", "claude", str(self.project)).returncode, 0)
        hooks = json.loads(run("hooks", "claude").stdout)
        self.assertIn(str(install), hooks["hooks"]["SessionStart"][0]["hooks"][0]["command"])
        payload = json.dumps(self.payload("SessionStart"))
        store = Store(self.home)
        with sqlite3.connect(store.path) as lock:
            lock.execute("BEGIN EXCLUSIVE")
            blocked = run("ingest", "claude", payload=payload)
            self.assertEqual((blocked.returncode, blocked.stdout, blocked.stderr), (0, "", ""))
        self.assertFalse(read_panel(self.home, self.roots[0], self.roots)["sessions"])
        observed = run("ingest", "claude", payload=payload)
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr), (0, "", ""))
        self.assertEqual(read_panel(self.home, self.roots[0], self.roots)["sessions"][0]["state"],
                         "session_started")
        self.assertNotIn(b"private prompt", store.path.read_bytes())
        self.assertEqual(run("ingest", "claude", payload="[" * 3000).returncode, 0)
        self.assertEqual(run("ingest", "claude", payload="x" * (512 * 1024 + 1)).returncode, 0)
        self.assertEqual(run("disable", "claude", str(self.project)).returncode, 0)
        self.assertFalse(read_panel(self.home, self.roots[0], self.roots)["sessions"])

    def git_repo(self):
        """A main checkout on `main` and a linked worktree whose .git file points into it, detached."""
        repo, tree = self.home / "repo", self.home / "trees" / "wt"
        (repo / ".git" / "worktrees" / "wt").mkdir(parents=True)
        (repo / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
        (repo / ".git" / "worktrees" / "wt" / "commondir").write_text("../..\n")
        (repo / ".git" / "worktrees" / "wt" / "HEAD").write_text("0123456789abcdef\n")
        (tree / "frontend").mkdir(parents=True)
        (tree / ".git").write_text(f"gitdir: {repo}/.git/worktrees/wt\n")
        return Path(os.path.realpath(repo)), Path(os.path.realpath(tree))

    def test_git_place_and_repo_attribution(self):
        repo, tree = self.git_repo()
        (repo / "src").mkdir()
        self.assertEqual(git_place(str(repo / "src")), (str(repo), str(repo), "main"))
        self.assertEqual(git_place(str(tree / "frontend")), (str(repo), str(tree), "0123456"))
        roots = [str(tree / "frontend")]
        event, place = normalize("codex", dict(self.payload("SessionStart"), cwd=str(tree)), roots, self.now)
        self.assertEqual((event.project, place), (str(repo), Place("codex", str(repo), event.session,
                                                                   str(tree), "0123456", self.now)))
        other = self.home / "other"
        (other / ".git").mkdir(parents=True)
        (other / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
        self.assertFalse(normalize("codex", dict(self.payload("SessionStart"), cwd=str(other)), roots, self.now))
        self.assertEqual(activity_run(["enable", "codex", roots[0]], self.home, roots, []), 0)
        Store(self.home).append([event, place])
        session, = read_panel(self.home, roots[0], roots)["sessions"]
        self.assertEqual((session["worktree"], session["branch"]), (str(tree), "0123456"))

    def test_sibling_and_bare_worktrees_and_upgrade_rekey(self):
        repo, tree = self.git_repo()
        sibling = self.home / "trees" / "wt2"
        (repo / ".git" / "worktrees" / "wt2").mkdir()
        (repo / ".git" / "worktrees" / "wt2" / "commondir").write_text("../..\n")
        (repo / ".git" / "worktrees" / "wt2" / "HEAD").write_text("ref: refs/heads/other\n")
        sibling.mkdir()
        (sibling / ".git").write_text(f"gitdir: {repo}/.git/worktrees/wt2\n")
        event = normalize("codex", dict(self.payload("SessionStart"), cwd=str(tree)), [str(sibling)], self.now)[0]
        self.assertEqual(event.project, str(repo))
        bare, linked = Path(os.path.realpath(self.home)) / "bare.git", Path(os.path.realpath(self.home)) / "linked"
        (bare / "worktrees" / "b").mkdir(parents=True)
        (bare / "worktrees" / "b" / "commondir").write_text("../..\n")
        (bare / "worktrees" / "b" / "HEAD").write_text("ref: refs/heads/fix+ui\n")
        linked.mkdir()
        (linked / ".git").write_text(f"gitdir: {bare}/worktrees/b\n")
        self.assertEqual(git_place(str(linked)), (str(bare), str(linked), "fix+ui"))
        self.assertEqual(project_key(str(linked)), project_key(str(bare)))
        # v0.8.0 stored rows under the raw registered root.
        old = str(tree / "frontend")
        store = Store(self.home)
        store.set_enabled(old, "codex", True)
        store.append([Event("codex", old, "s", "working", self.now)])
        board = read_board(self.home, old, [old])
        self.assertEqual((board["enabled"], len(board["sessions"])), (["codex"], 1))

    def test_all_reads_kept_and_subagents_close_at_session_end(self):
        reads = [self.event("skill_read", idx / 1000, subject=f"s{idx}") for idx in range(250)]
        self.assertEqual(len(project_events(reads, self.now + 1)[0]["observations"]), 250)
        events = [self.event("child_started", 1, child="a"), self.event("session_ended", 5),
                  self.event("child_finished", 9, child="a")]
        sub, = project_events(events, self.now + 10)[0]["subagent_list"]
        self.assertEqual(sub["end"], self.now + 5)

    def test_resumed_session_reopens_without_start_mark(self):
        store = Store(self.home)
        store.set_enabled(self.roots[0], "codex", True)
        with patch("hud_activity.store.MAX_EVENTS", 3):
            store.append([self.event("session_started", -20),
                          *[self.event("working", -10 + idx, turn=str(idx)) for idx in range(5)]])
        self.assertIn("session_started", [e.kind for e in store.read(self.roots[0], self.now)[1]])
        events = [self.event("child_started", 1, child="a"), self.event("session_ended", 2),
                  self.event("working", 3, turn="resumed"),
                  self.event("tool_started", 4, turn="resumed", child="t", subject="read")]
        state = project_events(events, self.now + 5, [self.stage("plan", 0)])[0]
        self.assertEqual((state["state"], state["tools"], state["stages"][-1]["end"], state["subagent_list"][0]["end"]),
                         ("tool_started", 1, None, self.now + 2))

    def test_ingest_requests_stage_only_for_enabled_session_start(self):
        (self.home / "projects.json").write_text(json.dumps({self.roots[0]: self.now}))
        Store(self.home).set_enabled(self.roots[0], "claude", True)

        def hook(provider, name):
            stdin = io.TextIOWrapper(io.BytesIO(json.dumps(self.payload(name)).encode()))
            out = io.StringIO()
            with patch("sys.stdin", stdin), contextlib.redirect_stdout(out), \
                    patch("hud_activity.cli.shutil.which", return_value="/bin/agent-hud"):
                self.assertEqual(ingest([provider, name], self.home), 0)
            return out.getvalue()

        output = json.loads(hook("claude", "SessionStart"))["hookSpecificOutput"]
        self.assertEqual(output["hookEventName"], "SessionStart")
        self.assertIn("agent-hud stage set", output["additionalContext"])
        self.assertEqual((hook("codex", "SessionStart"), hook("claude", "PreToolUse")), ("", ""))


if __name__ == "__main__":
    unittest.main()
