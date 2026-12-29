"""File outcomes for design-A §§ 1–3, 5 and isol's per-file approval decision."""
import importlib.util
import io
from contextlib import redirect_stdout
import json
import os
from pathlib import Path
import shutil
import subprocess
import socketserver
import threading
import urllib.request
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
# 실제 agy 의 모델 입력을 재는 검사는 측정 스크립트 경로를 이 변수로 받는다. 없으면 건너뛴다.
AGY_PROBE = os.environ.get("AGENT_HUD_TEST_AGY_PROBE")
needs_agy_probe = unittest.skipUnless(AGY_PROBE and shutil.which("agy"),
                                      "SKIP: 실제 agy 측정 (AGENT_HUD_TEST_AGY_PROBE 없음 또는 agy 없음)")


class AgyExcludeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="agy-engine-")
        base = Path(self.temp.name).resolve()
        self.project = base / "project"
        self.project.mkdir()
        self.home = base / "home"
        self.home.mkdir()
        self.data = base / "hud"
        self.data.mkdir()
        self.env = patch.dict(os.environ, {"HOME": str(self.home), "AGENT_HUD_HOME": str(self.data), "CODEX_HOME": str(self.home / ".codex")})
        self.env.start()
        spec = importlib.util.spec_from_file_location("agy_hud", ROOT / "server.py")
        self.hud = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.hud)
        self.run_git("init", "-q")
        self.group = {"skills": ["inside"], "agy_plugins": ["keep-plugin"]}
        self.inventory = {"skills": ["inside", "outside"], "plugins": ["keep-plugin", "off-plugin"]}
        self.skills = self.project / ".agents/skills.json"
        self.plugins = self.project / ".agents/plugins.json"

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def run_git(self, *args):
        subprocess.run(["git", "-C", str(self.project), *args], check=True, capture_output=True,
                       env={**os.environ, "HOME": str(self.home), "GIT_CONFIG_NOSYSTEM": "1"})

    def plan(self, group=None, inventory=None):
        return self.hud._agy_exclude_plan(str(self.project), group or self.group, inventory or self.inventory)

    def apply(self, plan=None, **kwargs):
        return self.hud._agy_exclude_apply(plan or self.plan(), **kwargs)

    def make(self, path, content):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)

    def test_r3_reapply_does_not_restore_original_json_bytes_after_edit(self):
        # R3: a user edit prevents restoring stale original bytes; JSON can be reserialized.
        self.make(self.skills, '{"exclude": []}\n')
        self.assertTrue(self.apply(approved=True)[0])
        self.skills.write_text('{"exclude" : ["outside"]}\n')
        inventory = {**self.inventory, 'skills': ['inside', 'outside', 'second']}
        self.assertTrue(self.apply(self.plan(inventory=inventory), approved=True)[0])
        release = self.hud._agy_exclude_plan(str(self.project), {'skills': [], 'agy_plugins': []}, {'skills': [], 'plugins': []})
        self.assertTrue(self.apply(release, approved=True)[0])
        self.assertNotEqual(self.skills.read_text(), '{"exclude": []}\n')

    def test_inventory_keeps_same_runtime_name_and_unsupported_source(self):
        # design-A §1 and remeasure-A12: matching names hide all ordinary
        # sources, but the CLI global source remains in the model list.
        paths = [self.project / ".agents/skills/project-copy/SKILL.md",
                 self.home / ".gemini/config/skills/global-copy/SKILL.md",
                 self.home / ".gemini/antigravity-cli/skills/cli-copy/SKILL.md"]
        for index, path in enumerate(paths):
            self.make(path, f"---\nname: shared-runtime\ndescription: example {index}\n---\nbody {index}\n")
        inventory = self.hud._agy_skill_inventory(str(self.project))
        same = [item for item in inventory["excludable"] if item["name"] == "shared-runtime"]
        self.assertEqual({item["skill_file"] for item in same}, {str(paths[0]), str(paths[1])})
        self.assertEqual([item["skill_file"] for item in inventory["unsupported"]], [str(paths[2])])
        self.assertNotEqual(same[0]["fingerprint"], same[1]["fingerprint"])

    def test_group_preview_keeps_selected_runtime_name_and_source_paths(self):
        # design-A §§1,3: a name shared by a selected source and another source
        # cannot be blocked as a whole; preview is read-only and names paths.
        chosen = self.project / ".agents/skills/selected/SKILL.md"
        other = self.home / ".agents/skills/other/SKILL.md"
        outside = self.home / ".gemini/config/skills/third/SKILL.md"
        self.make(chosen, "---\nname: shared\ndescription: selected\n---\none\n")
        self.make(other, "---\nname: shared\ndescription: other\n---\ntwo\n")
        self.make(outside, "---\nname: outside\ndescription: outside\n---\nthree\n")
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": ["selected"],
            "sources": {"selected": str(chosen.parent)}, "plugins": []}}))
        preview = self.hud._agy_group_preview(str(self.project), "work")
        item = preview["plan"]["files"][0]
        self.assertEqual(item["added"], ["outside"])
        self.assertEqual(set(preview["conflicts"][0]["sources"]), {str(chosen.parent), str(other.parent)})
        self.assertFalse(self.skills.exists())
        self.assertFalse(Path(self.hud.SETS_FILE + ".restore").exists())
        outside.write_text(outside.read_text() + "changed\n")
        self.assertNotEqual(preview["fingerprint"], self.hud._agy_group_preview(str(self.project), "work")["fingerprint"])

    def test_preview_api_is_read_only(self):
        # design-A §3: preview reads the current checkout without writing files.
        self.make(self.home / ".agents/skills/outside/SKILL.md",
                  "---\nname: outside\ndescription: test\n---\nbody\n")
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        Path(self.hud.PROJECTS_FILE).write_text(json.dumps({str(self.project): 1}))
        with socketserver.ThreadingTCPServer(("127.0.0.1", 0), self.hud.Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                url = f"http://127.0.0.1:{server.server_address[1]}/api/agy-preview"
                request = urllib.request.Request(url, data=json.dumps({"project": str(self.project), "group": "work"}).encode(),
                                                 headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(request) as response:
                    result = json.load(response)
            finally:
                server.shutdown()
                thread.join()
        self.assertTrue(result["ok"])
        self.assertEqual(result["preview"]["plan"]["files"][0]["added"], ["outside"])
        self.assertFalse(self.skills.exists())
        self.assertFalse(Path(self.hud.SETS_FILE + ".restore").exists())

    def test_public_preview_shows_entire_json_diff_and_line_format(self):
        # B2 단계 5·9: 팀 파일 승인 전에 다른 키와 전체 변경, 줄바꿈을 확인한다.
        self.make(self.home / ".agents/skills/outside/SKILL.md", "---\nname: outside\ndescription: x\n---\nbody\n")
        self.skills.parent.mkdir(parents=True)
        original = b'{\r\n    "other": 1,\r\n    "exclude": ["user"]\r\n}'
        self.skills.write_bytes(original)
        self.run_git("add", ".agents/skills.json")
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        preview = self.hud._agy_public_preview(self.hud._agy_group_preview(str(self.project), "work"))
        file = preview["plan"]["files"][0]
        self.assertTrue(file["tracked_approval_required"])
        diff = '\n'.join(file["diff"])
        self.assertIn('"other": 1', diff)
        self.assertIn('-    "exclude": ["user"]', diff)
        self.assertIn('+    "outside"', diff)
        self.assertEqual(file["diff_format"]["before"], {"line_endings": "CRLF", "final_newline": False})
        self.assertEqual(self.skills.read_bytes(), original)

    def test_unapproved_mcp_returns_preview_without_adding_excludes(self):
        # design-A §3: old MCP requests keep Claude behavior and return a plan,
        # without writing new agy settings until explicit user approval.
        self.make(self.home / ".agents/skills/outside/SKILL.md",
                  "---\nname: outside\ndescription: test\n---\nbody\n")
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        Path(self.hud.PROJECTS_FILE).write_text(json.dumps({str(self.project): 1}))
        result = self.hud._mcp_set_active_task_group(str(self.project), "work")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["agy_preview"]["plan"]["files"][0]["added"], ["outside"])
        self.assertFalse(self.skills.exists())
        self.assertEqual(json.loads(Path(self.hud.SETS_FILE).read_text())[str(self.project)], "work")

    def test_unapproved_cli_returns_plan_and_does_not_write_agy(self):
        # design-A §3: existing CLI application returns an unapproved plan.
        self.make(self.home / ".agents/skills/outside/SKILL.md",
                  "---\nname: outside\ndescription: test\n---\nbody\n")
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(self.hud.cli_apply("work", str(self.project)), 0)
        self.assertIn('"added": [\n          "outside"', output.getvalue())
        self.assertFalse(self.skills.exists())

    def test_unapproved_activate_returns_plan_and_does_not_write_agy(self):
        # design-A §3: activation without approval changes only existing group behavior.
        self.make(self.home / ".agents/skills/outside/SKILL.md",
                  "---\nname: outside\ndescription: test\n---\nbody\n")
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        Path(self.hud.PROJECTS_FILE).write_text(json.dumps({str(self.project): 1}))
        with socketserver.ThreadingTCPServer(("127.0.0.1", 0), self.hud.Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                url = f"http://127.0.0.1:{server.server_address[1]}/api/activate"
                request = urllib.request.Request(url, data=json.dumps({"project": str(self.project), "group": "work"}).encode(),
                                                 headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(request) as response:
                    result = json.load(response)
            finally:
                server.shutdown()
                thread.join()
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["agy_preview"]["plan"]["files"][0]["added"], ["outside"])
        self.assertFalse(self.skills.exists())

    def test_unapproved_group_off_keeps_agy_file_and_ownership(self):
        # design-A §§2–3: a legacy request must not lose HUD ownership or write agy.
        self.assertTrue(self.apply(approved=True)[0])
        before = self.skills.read_bytes()
        saved = json.loads(Path(self.hud.SETS_FILE + ".restore").read_text())[str(self.project)]["agy"]
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        Path(self.hud.PROJECTS_FILE).write_text(json.dumps({str(self.project): 1}))
        self.assertTrue(self.hud._mcp_set_active_task_group(str(self.project), "work")["ok"])
        self.assertTrue(self.hud._mcp_set_active_task_group(str(self.project), None)["ok"])
        self.assertEqual(self.skills.read_bytes(), before)
        remaining = json.loads(Path(self.hud.SETS_FILE + ".restore").read_text())[str(self.project)]["agy"]
        self.assertEqual(remaining, saved)

    def test_group_application_reports_interrupted_agy_without_writing(self):
        # latest decision 2: a later unapproved operation only reports pending recovery.
        plan = self.plan()
        replace = self.hud._replace_text
        def stop(path, text, **kwargs):
            if path == str(self.plugins) and text is not None:
                raise SystemExit("simulated interruption")
            return replace(path, text, **kwargs)
        with patch.object(self.hud, "_replace_text", side_effect=stop):
            with self.assertRaises(SystemExit):
                self.apply(plan, approved=True)
        self.assertTrue(self.skills.exists())
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        before = self.skills.read_bytes()
        self.assertEqual(self.hud._task_group_status(str(self.project))["agy_recovery"], "required")
        ok, error = self.hud.assign_set("work", str(self.project))
        self.assertFalse(ok)
        self.assertIn("recovery required", error)
        self.assertEqual(self.skills.read_bytes(), before)
        self.assertIn("agy_pending", json.loads(Path(self.hud.SETS_FILE + ".restore").read_text())[str(self.project)])

    def test_group_application_stops_when_recovery_conflicts(self):
        # decision 1: pending recovery blocks the next group operation.
        plan = self.plan()
        replace = self.hud._replace_text
        def interfere(path, text, **kwargs):
            if path == str(self.plugins) and text is not None:
                self.skills.write_text('{"exclude": ["user"]}')
                raise OSError("interrupted")
            return replace(path, text, **kwargs)
        with patch.object(self.hud, "_replace_text", side_effect=interfere):
            self.assertFalse(self.apply(plan, approved=True)[0])
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        ok, error = self.hud.assign_set("work", str(self.project))
        self.assertFalse(ok)
        self.assertIn("recovery required", error)
        self.assertFalse(Path(self.hud.SETS_FILE).exists())
        self.assertEqual(json.loads(self.skills.read_text())["exclude"], ["user"])

    def test_approved_group_apply_off_and_changed_plan(self):
        # design-A §§3,5: approved unchanged plan applies; OFF returns to start.
        self.make(self.home / ".agents/skills/outside/SKILL.md",
                  "---\nname: outside\ndescription: test\n---\nbody\n")
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        preview = self.hud._agy_group_preview(str(self.project), "work")
        ok, error = self.hud.assign_set_approved("work", str(self.project), preview["fingerprint"], [])
        self.assertTrue(ok, error)
        self.assertEqual(json.loads(self.skills.read_text())["exclude"], ["outside"])
        stale = self.hud._agy_group_preview(str(self.project), "")
        self.skills.write_text('{"exclude": ["outside", "user"]}')
        self.assertFalse(self.hud.assign_set_approved("", str(self.project), stale["fingerprint"], [])[0])
        fresh = self.hud._agy_group_preview(str(self.project), "")
        ok, error = self.hud.assign_set_approved("", str(self.project), fresh["fingerprint"], [])
        self.assertTrue(ok, error)
        self.assertEqual(json.loads(self.skills.read_text())["exclude"], ["user"])

    def test_unapproved_release_reports_remaining_agy_to_cli_and_mcp(self):
        # gap D9: OFF without agy approval preserves owned entries and says how to release them.
        self.make(self.home / ".agents/skills/outside/SKILL.md", "---\nname: outside\ndescription: x\n---\nbody\n")
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        Path(self.hud.PROJECTS_FILE).write_text(json.dumps({str(self.project): 1}))
        for via in ("mcp", "cli"):
            preview = self.hud._agy_group_preview(str(self.project), "work")
            self.assertTrue(self.hud.assign_set_approved("work", str(self.project), preview["fingerprint"], [])[0])
            if via == "mcp":
                result = self.hud._mcp_set_active_task_group(str(self.project), None)
                self.assertTrue(result["ok"])
                message = result["error"]
            else:
                output = io.StringIO()
                with redirect_stdout(output), patch("sys.stderr", output):
                    self.assertEqual(self.hud.cli_apply("", str(self.project)), 0)
                message = output.getvalue()
            self.assertIn(".agents/skills.json", message)
            self.assertIn("approval", message.lower())
            self.assertEqual(json.loads(self.skills.read_text())["exclude"], ["outside"])

    def test_symlinked_project_allows_approved_group(self):
        # gap D4a: a project alias denotes the same checkout.
        alias = self.project.parent / "alias"
        alias.symlink_to(self.project, target_is_directory=True)
        self.make(self.home / ".agents/skills/outside/SKILL.md", "---\nname: outside\ndescription: x\n---\nbody\n")
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        preview = self.hud._agy_group_preview(str(alias), "work")
        ok, error = self.hud.assign_set_approved("work", str(alias), preview["fingerprint"], [])
        self.assertTrue(ok, error)
        self.assertEqual(json.loads(self.skills.read_text())["exclude"], ["outside"])

    def test_broken_agy_file_does_not_block_claude_group(self):
        # gap D4b, isol no Claude regression: leave broken agy file intact and explain the skip.
        self.make(self.skills, '{invalid')
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        preview = self.hud._agy_group_preview(str(self.project), "work")
        self.assertTrue(preview["plan"]["files"][0]["blocked"])
        ok, error = self.hud.assign_set_approved("work", str(self.project), preview["fingerprint"], [])
        self.assertTrue(ok, error)
        self.assertIn("agy", error.lower())
        self.assertEqual(self.skills.read_text(), '{invalid')
        self.assertEqual(json.loads(Path(self.hud.SETS_FILE).read_text())[str(self.project)], "work")

    def test_claude_failure_rolls_back_approved_agy_and_assignment(self):
        # decision 1: agy precedes Claude; a Claude failure restores agy and old assignment.
        self.make(self.home / ".agents/skills/outside/SKILL.md",
                  "---\nname: outside\ndescription: test\n---\nbody\n")
        Path(self.hud.MODES_FILE).write_text(json.dumps({"old": {"skills": [], "plugins": []},
                                                       "work": {"skills": [], "plugins": []}}))
        self.assertTrue(self.hud.assign_set("old", str(self.project))[0])
        preview = self.hud._agy_group_preview(str(self.project), "work")
        def fail(name, project, **kwargs):
            self.assertEqual(json.loads(self.skills.read_text())["exclude"], ["outside"])
            return False, "injected Claude failure"
        with patch.object(self.hud, "_assign_set", side_effect=fail):
            ok, error = self.hud.assign_set_approved("work", str(self.project), preview["fingerprint"], [])
        self.assertFalse(ok)
        self.assertIn("injected Claude failure", error)
        self.assertFalse(self.skills.exists())
        self.assertEqual(json.loads(Path(self.hud.SETS_FILE).read_text())[str(self.project)], "old")

    def test_missing_uninstalled_plugin_does_not_fail_approved_apply(self):
        # gap D2: Claude's original apply ignores plugins that are not installed.
        self.make(self.home / ".agents/skills/outside/SKILL.md", "---\nname: outside\ndescription: x\n---\nbody\n")
        Path(self.hud.LINK_DIRS_FILE).write_text(json.dumps({str(self.project): [".claude/skills", ".agents/skills"]}))
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": ["ghost@mkt"]}}))
        preview = self.hud._agy_group_preview(str(self.project), "work")
        ok, error = self.hud.assign_set_approved("work", str(self.project), preview["fingerprint"], [])
        self.assertTrue(ok, error)
        self.assertEqual(json.loads(self.skills.read_text())["exclude"], ["outside"])
        self.assertEqual(json.loads(Path(self.hud.SETS_FILE).read_text())[str(self.project)], "work")

    def test_postwrite_verification_failure_restores_claude_and_agy(self):
        # gap D2 and decision 1: failed verification restores previous assignment and writes.
        self.make(self.home / ".agents/skills/outside/SKILL.md", "---\nname: outside\ndescription: x\n---\nbody\n")
        Path(self.hud.LINK_DIRS_FILE).write_text(json.dumps({str(self.project): [".claude/skills", ".agents/skills"]}))
        Path(self.hud.MODES_FILE).write_text(json.dumps({"old": {"skills": [], "plugins": []}, "work": {"skills": [], "plugins": [], "instructions": "new instructions"}}))
        self.assertTrue(self.hud.assign_set("old", str(self.project))[0])
        preview = self.hud._agy_group_preview(str(self.project), "work")
        with patch.object(self.hud, "_group_disk_outcome", return_value={"Claude Code": {"missing": ["bad-skill"]}}):
            ok, error = self.hud.assign_set_approved("work", str(self.project), preview["fingerprint"], [])
        self.assertFalse(ok)
        self.assertIn("bad-skill", error)
        self.assertFalse(self.skills.exists())
        self.assertFalse((self.project / "AGENTS.md").exists())
        self.assertEqual(json.loads(Path(self.hud.SETS_FILE).read_text())[str(self.project)], "old")
        self.assertNotIn("agy_pending", self.hud._agy_restore_read().get(str(self.project), {}))

    @needs_agy_probe
    def test_approved_group_changes_agy_acp_model_list_and_restores(self):
        # design-A §§1,7 and remeasure-A12: approved project name exclusions
        # remove the outside skill from ACP model input until group OFF.
        skill = self.home / ".agents/skills/zz-test-outside/SKILL.md"
        self.make(skill, "---\nname: zz-test-outside\ndescription: test outside\n---\nbody\n")
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        probe = AGY_PROBE
        def model_names():
            result = subprocess.run(["python3", probe, "--home", str(self.home), "--cwd", str(self.project)],
                                    check=True, capture_output=True, text=True, timeout=90)
            data = json.loads(result.stdout)
            self.assertEqual(data["main_requests"], 1)
            return {item[0] for item in data["model"]}
        self.assertIn("zz-test-outside", model_names())
        preview = self.hud._agy_group_preview(str(self.project), "work")
        ok, error = self.hud.assign_set_approved("work", str(self.project), preview["fingerprint"], [])
        self.assertTrue(ok, error)
        self.assertNotIn("zz-test-outside", model_names())
        preview = self.hud._agy_group_preview(str(self.project), "")
        ok, error = self.hud.assign_set_approved("", str(self.project), preview["fingerprint"], [])
        self.assertTrue(ok, error)
        self.assertIn("zz-test-outside", model_names())

    def test_real_claude_switch_failure_rolls_back_approved_agy(self):
        # decision 1: a failure in the existing Claude switch write must leave
        # both agy settings and the previous assignment at their prior values.
        self.make(self.home / ".agents/skills/outside/SKILL.md",
                  "---\nname: outside\ndescription: test\n---\nbody\n")
        Path(self.hud.MODES_FILE).write_text(json.dumps({"old": {"skills": [], "plugins": []},
                                                       "work": {"skills": [], "plugins": []}}))
        self.assertTrue(self.hud.assign_set("old", str(self.project))[0])
        with patch.object(self.hud, "link_dirs", return_value=[".claude/skills"]), \
             patch.object(self.hud, "_set_plugins", return_value=(False, "switch failed")):
            preview = self.hud._agy_group_preview(str(self.project), "work")
            ok, error = self.hud.assign_set_approved("work", str(self.project), preview["fingerprint"], [])
        self.assertFalse(ok)
        self.assertIn("switch failed", error)
        self.assertFalse(self.skills.exists())
        self.assertEqual(json.loads(Path(self.hud.SETS_FILE).read_text())[str(self.project)], "old")

    def test_mcp_cannot_supply_agy_approval(self):
        # gap D10: an AI cannot authorize agy writes through MCP.
        self.make(self.home / ".agents/skills/outside/SKILL.md", "---\nname: outside\ndescription: x\n---\nbody\n")
        self.make(self.skills, '{}\n')
        self.run_git("add", ".agents/skills.json")
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        Path(self.hud.PROJECTS_FILE).write_text(json.dumps({str(self.project): 1}))
        preview = self.hud._agy_group_preview(str(self.project), "work")
        approval = {"project": str(self.project), "fingerprint": preview["fingerprint"], "files": []}
        approval["files"] = [".agents/skills.json"]
        with self.assertRaises(TypeError):
            self.hud._mcp_set_active_task_group(str(self.project), "work", approval)
        self.assertEqual(self.skills.read_text(), '{}\n')
        result = self.hud._mcp_set_active_task_group(str(self.project), "work")
        self.assertTrue(result["ok"], result)
        self.assertIn("agy_preview", result)
        self.assertEqual(self.skills.read_text(), '{}\n')

    def test_approved_cli_applies_the_preview(self):
        # design-A §3: CLI writes only with the explicitly approved plan fingerprint.
        self.make(self.home / ".agents/skills/outside/SKILL.md", "---\nname: outside\ndescription: x\n---\nbody\n")
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        preview = self.hud._agy_group_preview(str(self.project), "work")
        with redirect_stdout(io.StringIO()):
            result = self.hud.cli_apply("work", str(self.project), preview["fingerprint"], [])
        self.assertEqual(result, 0)
        self.assertEqual(json.loads(self.skills.read_text())["exclude"], ["outside"])

    def test_repo_approved_results_are_independent_per_checkout(self):
        # design-A §4: one failed checkout must not roll back a successful checkout.
        self.run_git("config", "user.name", "Test")
        self.run_git("config", "user.email", "test@example.invalid")
        self.make(self.project / "README", "test\n")
        self.run_git("add", "README")
        self.run_git("commit", "-qm", "base")
        other = self.project.parent / "other"
        self.run_git("worktree", "add", "--detach", str(other))
        self.make(self.home / ".agents/skills/outside/SKILL.md", "---\nname: outside\ndescription: x\n---\nbody\n")
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        Path(self.hud.PROJECTS_FILE).write_text(json.dumps({str(self.project): 1}))
        with socketserver.ThreadingTCPServer(("127.0.0.1", 0), self.hud.Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                url = f"http://127.0.0.1:{server.server_address[1]}/api/agy-preview"
                data = json.dumps({"project": str(self.project), "group": "work", "scope": "repo"}).encode()
                with urllib.request.urlopen(urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})) as response:
                    previews = json.load(response)
            finally:
                server.shutdown()
                thread.join()
        self.assertEqual(set(previews["previews"]), {str(self.project), str(other)})
        self.assertTrue(previews["ok"])
        first = self.hud._agy_group_preview(str(self.project), "work")
        approvals = {str(self.project): {"project": str(self.project), "fingerprint": first["fingerprint"], "files": []},
                     str(other): {"project": str(other), "fingerprint": "stale", "files": []}}
        result = self.hud.assign_set_repo("work", str(self.project), agy_approvals=approvals)
        self.assertTrue(result["results"][str(self.project)]["ok"], result)
        self.assertFalse(result["results"][str(other)]["ok"], result)
        self.assertEqual(json.loads(self.skills.read_text())["exclude"], ["outside"])
        self.assertFalse((other / ".agents/skills.json").exists())

    def test_activate_api_applies_approved_checkout_plan(self):
        # design-A §3: only the previewed checkout and fingerprint authorize writes.
        self.make(self.home / ".agents/skills/outside/SKILL.md", "---\nname: outside\ndescription: x\n---\nbody\n")
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        Path(self.hud.PROJECTS_FILE).write_text(json.dumps({str(self.project): 1}))
        preview = self.hud._agy_group_preview(str(self.project), "work")
        approval = {"project": str(self.project), "fingerprint": preview["fingerprint"], "files": []}
        with socketserver.ThreadingTCPServer(("127.0.0.1", 0), self.hud.Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                url = f"http://127.0.0.1:{server.server_address[1]}/api/activate"
                payload = {"project": str(self.project), "group": "work", "agy_approval": approval}
                request = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                                 headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(request) as response:
                    result = json.load(response)
            finally:
                server.shutdown()
                thread.join()
        self.assertTrue(result["ok"], result)
        self.assertEqual(json.loads(self.skills.read_text())["exclude"], ["outside"])

    def test_cli_command_accepts_fingerprint_and_file_approval(self):
        # design-A §3: the actual CLI arguments approve a specific tracked file.
        self.make(self.home / ".agents/skills/outside/SKILL.md", "---\nname: outside\ndescription: x\n---\nbody\n")
        self.make(self.skills, '{}\n')
        self.run_git("add", ".agents/skills.json")
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        preview = self.hud._agy_group_preview(str(self.project), "work")
        cmd = ["python3", str(ROOT / "server.py"), "apply", "work", str(self.project),
               "--agy-fingerprint", preview["fingerprint"], "--approve-agy-files", ".agents/skills.json"]
        result = subprocess.run(cmd, text=True, capture_output=True, env=os.environ.copy(), timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(self.skills.read_text())["exclude"], ["outside"])

    def test_interruption_recovery_requires_the_original_approved_plan(self):
        # latest recovery decision: reads report pending; an approved retry may
        # restore only that transaction, then requires a fresh preview.
        self.make(self.home / ".agents/skills/outside/SKILL.md", "---\nname: outside\ndescription: x\n---\nbody\n")
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        preview = self.hud._agy_group_preview(str(self.project), "work")
        with patch.object(self.hud, "_assign_set", side_effect=SystemExit("interrupted")):
            with self.assertRaises(SystemExit):
                self.hud.assign_set_approved("work", str(self.project), preview["fingerprint"], [])
        status = self.hud._task_group_status(str(self.project))
        self.assertEqual(status["agy_recovery"], "required")
        self.assertEqual(status["agy_recovery_fingerprint"], preview["fingerprint"])
        self.assertEqual(status["agy_recovery_paths"], [".agents/skills.json"])
        self.assertEqual(self.hud._agy_recovery_public(str(self.project)),
                         {"project": str(self.project), "fingerprint": preview["fingerprint"], "paths": [".agents/skills.json"]})
        before = self.skills.read_bytes()
        self.assertFalse(self.hud.assign_set_approved("work", str(self.project), "wrong", [])[0])
        self.assertEqual(self.skills.read_bytes(), before)
        ok, error = self.hud.assign_set_approved("work", str(self.project), preview["fingerprint"], [])
        self.assertFalse(ok)
        self.assertIn("preview again", error)
        self.assertFalse(self.skills.exists())
        fresh = self.hud._agy_group_preview(str(self.project), "work")
        self.assertTrue(self.hud.assign_set_approved("work", str(self.project), fresh["fingerprint"], [])[0])

    def test_recovery_of_committed_other_group_requires_new_preview(self):
        # gap D1: completing A is not a successful request to switch to B.
        self.make(self.home / ".agents/skills/outside/SKILL.md", "---\nname: outside\ndescription: x\n---\nbody\n")
        Path(self.hud.MODES_FILE).write_text(json.dumps({"A": {"skills": [], "plugins": []}, "B": {"skills": [], "plugins": []}}))
        preview = self.hud._agy_group_preview(str(self.project), "A")
        with patch.object(self.hud, "_agy_exclude_finalize_locked", side_effect=SystemExit("interrupted")):
            with self.assertRaises(SystemExit):
                self.hud.assign_set_approved("A", str(self.project), preview["fingerprint"], [])
        ok, error = self.hud.assign_set_approved("B", str(self.project), preview["fingerprint"], [])
        self.assertFalse(ok)
        self.assertIn("A", error)
        self.assertIn("preview again", error)
        self.assertEqual(json.loads(Path(self.hud.SETS_FILE).read_text())[str(self.project)], "A")

    def test_recovery_of_tracked_file_requires_file_approval(self):
        # gap D11 and isol per-file approval: recovery also needs file approval.
        self.make(self.home / ".agents/skills/outside/SKILL.md", "---\nname: outside\ndescription: x\n---\nbody\n")
        self.make(self.skills, '{}\n')
        self.run_git("add", ".agents/skills.json")
        Path(self.hud.MODES_FILE).write_text(json.dumps({"A": {"skills": [], "plugins": []}}))
        preview = self.hud._agy_group_preview(str(self.project), "A")
        with patch.object(self.hud, "_assign_set", side_effect=SystemExit("interrupted")):
            with self.assertRaises(SystemExit):
                self.hud.assign_set_approved("A", str(self.project), preview["fingerprint"], [".agents/skills.json"])
        before = self.skills.read_bytes()
        ok, error = self.hud.assign_set_approved("A", str(self.project), preview["fingerprint"], [])
        self.assertFalse(ok)
        self.assertIn("approval", error)
        self.assertEqual(self.skills.read_bytes(), before)
        ok, error = self.hud.assign_set_approved("A", str(self.project), preview["fingerprint"], [".agents/skills.json"])
        self.assertFalse(ok)
        self.assertIn("preview again", error)
        self.assertEqual(self.skills.read_bytes(), b'{}\n')

    def test_changed_checkout_identity_can_release_ownership_after_review(self):
        # gap D3: after git init, review can relinquish HUD ownership without changing user files.
        project = self.project.parent / "not-git"
        project.mkdir()
        self.make(self.home / ".agents/skills/outside/SKILL.md", "---\nname: outside\ndescription: x\n---\nbody\n")
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        preview = self.hud._agy_group_preview(str(project), "work")
        self.assertTrue(self.hud.assign_set_approved("work", str(project), preview["fingerprint"], [])[0])
        skills = project / ".agents/skills.json"
        before = skills.read_bytes()
        subprocess.run(["git", "-C", str(project), "init", "-q"], check=True, env=os.environ.copy())
        self.assertEqual(self.hud._task_group_status(str(project))["agy_recovery"], "required")
        self.assertEqual(self.hud._agent_status_here(str(project))["cells"]["Antigravity"]["exclude"], "recovery")
        recovery = self.hud._agy_recovery_public(str(project))
        self.assertTrue(recovery["ownership_release"])
        self.assertEqual(recovery["paths"], [".agents/skills.json"])
        ok, error = self.hud.assign_set_approved("work", str(project), recovery["fingerprint"], [])
        self.assertFalse(ok)
        self.assertIn("approval", error)
        ok, error = self.hud.assign_set_approved("work", str(project), recovery["fingerprint"], recovery["paths"])
        self.assertFalse(ok)
        self.assertIn("preview again", error)
        self.assertEqual(skills.read_bytes(), before)
        self.assertFalse(self.hud._agy_restore_read().get(str(project), {}).get("agy"))
        self.hud._agy_group_preview(str(project), "work")

    def test_switch_removes_only_owned_names_from_first_group(self):
        # design-A §§1–2: changing groups releases HUD-owned names that enter
        # the new group, without disturbing a pre-existing user exclusion.
        outside = self.home / ".agents/skills/outside/SKILL.md"
        self.make(outside, "---\nname: outside\ndescription: x\n---\nbody\n")
        self.make(self.skills, '{"exclude": ["user"]}')
        Path(self.hud.MODES_FILE).write_text(json.dumps({
            "one": {"skills": [], "plugins": []},
            "two": {"skills": ["outside"], "sources": {"outside": str(outside.parent)}, "plugins": []}}))
        one = self.hud._agy_group_preview(str(self.project), "one")
        self.assertTrue(self.hud.assign_set_approved("one", str(self.project), one["fingerprint"], [])[0])
        self.assertEqual(json.loads(self.skills.read_text())["exclude"], ["user", "outside"])
        two = self.hud._agy_group_preview(str(self.project), "two")
        ok, error = self.hud.assign_set_approved("two", str(self.project), two["fingerprint"], [])
        self.assertTrue(ok, error)
        self.assertEqual(json.loads(self.skills.read_text())["exclude"], ["user"])

    def test_approved_plan_rejects_group_or_source_changes(self):
        # design-A §3: the selected definition and observed sources are re-read
        # before any project file is written.
        outside = self.home / ".agents/skills/outside/SKILL.md"
        self.make(outside, "---\nname: outside\ndescription: x\n---\nbody\n")
        modes = Path(self.hud.MODES_FILE)
        modes.write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        preview = self.hud._agy_group_preview(str(self.project), "work")
        outside.write_text(outside.read_text() + "changed\n")
        self.assertFalse(self.hud.assign_set_approved("work", str(self.project), preview["fingerprint"], [])[0])
        self.assertFalse(self.skills.exists())
        preview = self.hud._agy_group_preview(str(self.project), "work")
        modes.write_text(json.dumps({"work": {"skills": [], "plugins": [], "instructions": "Changed"}}))
        self.assertFalse(self.hud.assign_set_approved("work", str(self.project), preview["fingerprint"], [])[0])
        self.assertFalse(self.skills.exists())
        self.assertFalse((self.project / "AGENTS.md").exists())

    def test_approved_plan_detects_selected_source_outside_scanned_roots(self):
        # design-A §3: selected original content must be rechecked even if it
        # lives outside agy's ordinary discovery roots.
        source = self.project.parent / "library" / "skill" / "SKILL.md"
        self.make(source, "---\nname: selected\ndescription: test\n---\nbody\n")
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": ["selected"],
            "sources": {"selected": str(source.parent)}, "plugins": []}}))
        preview = self.hud._agy_group_preview(str(self.project), "work")
        source.write_text(source.read_text() + "changed\n")
        ok, error = self.hud.assign_set_approved("work", str(self.project), preview["fingerprint"], [])
        self.assertFalse(ok)
        self.assertIn("preview again", error)
        self.assertFalse(self.skills.exists())

    def test_agy_plugin_selection_round_trips_and_changes_definition_hash(self):
        # design-A §1: null means unmanaged; [] explicitly selects no plugins.
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        entry = self.hud.read_sets()["work"]
        original = self.hud._group_definition_hash(entry)
        self.assertTrue(self.hud.modify_group("agy_plugins", "work", [])[0])
        empty = self.hud.read_sets()["work"]
        self.assertEqual(empty["agy_plugins"], [])
        self.assertNotEqual(self.hud._group_definition_hash(empty), original)
        self.hud._mcp_edit_task_group("work", "agy_plugins", agy_plugins=["zzplug"])
        self.assertEqual(self.hud.read_sets()["work"]["agy_plugins"], ["zzplug"])
        with redirect_stdout(io.StringIO()):
            self.assertEqual(self.hud.cli_groups(["agy-plugins", "work", "null"]), 0)
        self.assertIsNone(self.hud.read_sets()["work"]["agy_plugins"])
        self.assertEqual(self.hud._group_definition_hash(self.hud.read_sets()["work"]), original)
        self.assertFalse(self.hud.modify_group("agy_plugins", "work", ["dup", "dup"])[0])

    def test_switch_from_managed_plugins_to_unmanaged_restores_owned_only(self):
        # gap D6: null stops management after releasing the previous group's exclusions.
        self.make(self.home / ".gemini/config/plugins/zzplug/plugin.json", '{"name":"zzplug"}')
        self.make(self.plugins, '{"exclude":["user-plugin"]}')
        Path(self.hud.MODES_FILE).write_text(json.dumps({"managed": {"skills": [], "plugins": [], "agy_plugins": []},
                                                       "unmanaged": {"skills": [], "plugins": [], "agy_plugins": None}}))
        first = self.hud._agy_group_preview(str(self.project), "managed")
        self.assertTrue(self.hud.assign_set_approved("managed", str(self.project), first["fingerprint"], [])[0])
        self.assertEqual(json.loads(self.plugins.read_text())["exclude"], ["user-plugin", "zzplug"])
        second = self.hud._agy_group_preview(str(self.project), "unmanaged")
        self.assertTrue(self.hud.assign_set_approved("unmanaged", str(self.project), second["fingerprint"], [])[0])
        self.assertEqual(json.loads(self.plugins.read_text())["exclude"], ["user-plugin"])

    @needs_agy_probe
    def test_agy_plugin_acp_exclusion_restore_and_global_disabled(self):
        # design-A §§1,7: explicit [] disables plugin skill and rule until OFF;
        # globally disabled remains disabled even when the group selects it.
        plugin = self.home / ".gemini/config/plugins/zzplug"
        self.make(plugin / "plugin.json", '{"name":"different-display-name"}')
        self.make(plugin / "skills/zz-plugin-skill/SKILL.md", "---\nname: zz-plugin-skill\ndescription: test\n---\nbody\n")
        self.make(plugin / "rules/AGENTS.md", "MARK-PLUGIN-RULE\n")
        modes = Path(self.hud.MODES_FILE)
        modes.write_text(json.dumps({"work": {"skills": [], "plugins": [], "agy_plugins": []},
                                     "unmanaged": {"skills": [], "plugins": []},
                                     "selected": {"skills": [], "plugins": [], "agy_plugins": ["zzplug"]}}))
        probe = AGY_PROBE
        def probe_model():
            proc = subprocess.run(["python3", probe, "--home", str(self.home), "--cwd", str(self.project)],
                                  check=True, capture_output=True, text=True, timeout=90)
            data = json.loads(proc.stdout)
            self.assertEqual(data["main_requests"], 1)
            return {item[0] for item in data["model"]}, data["marks"]
        names, marks = probe_model()
        self.assertIn("zz-plugin-skill", names)
        self.assertIn("MARK-PLUGIN-RULE", marks)
        unmanaged = self.hud._agy_group_preview(str(self.project), "unmanaged")
        self.assertIsNone(unmanaged["agy_plugins"]["selection"])
        self.assertEqual(unmanaged["agy_plugins"]["candidates"][0]["name"], "zzplug")
        self.assertTrue(self.hud.assign_set_approved("unmanaged", str(self.project), unmanaged["fingerprint"], [])[0])
        self.assertFalse(self.plugins.exists())
        preview = self.hud._agy_group_preview(str(self.project), "work")
        self.assertEqual(next(item for item in preview["plan"]["files"] if item["path"] == ".agents/plugins.json")["added"], ["zzplug"])
        ok, error = self.hud.assign_set_approved("work", str(self.project), preview["fingerprint"], [])
        self.assertTrue(ok, error)
        self.assertIn("/.agents/plugins.json\n", (self.project / ".git/info/exclude").read_text())
        names, marks = probe_model()
        self.assertNotIn("zz-plugin-skill", names)
        self.assertNotIn("MARK-PLUGIN-RULE", marks)
        preview = self.hud._agy_group_preview(str(self.project), "")
        ok, error = self.hud.assign_set_approved("", str(self.project), preview["fingerprint"], [])
        self.assertTrue(ok, error)
        self.assertFalse(self.plugins.exists())
        self.assertNotIn("/.agents/plugins.json\n", (self.project / ".git/info/exclude").read_text())
        names, marks = probe_model()
        self.assertIn("zz-plugin-skill", names)
        self.assertIn("MARK-PLUGIN-RULE", marks)
        subprocess.run(["agy", "plugin", "disable", "zzplug"], cwd=self.project, check=True,
                       env={**os.environ, "HOME": str(self.home)}, capture_output=True)
        preview = self.hud._agy_group_preview(str(self.project), "selected")
        self.assertTrue(preview["agy_plugins"]["candidates"][0]["disabled"])
        ok, error = self.hud.assign_set_approved("selected", str(self.project), preview["fingerprint"], [])
        self.assertTrue(ok, error)
        names, marks = probe_model()
        self.assertNotIn("zz-plugin-skill", names)
        self.assertNotIn("MARK-PLUGIN-RULE", marks)

    def test_unscanned_configured_plugins_stop_only_managed_plugin_writes(self):
        # design-A §1: do not claim a complete plugin inventory when entries
        # reference additional roots that discovery has not examined.
        self.make(self.plugins, '{"entries": [{"path": "extra"}]}')
        Path(self.hud.MODES_FILE).write_text(json.dumps({"managed": {"skills": [], "plugins": [], "agy_plugins": []},
                                                       "unmanaged": {"skills": [], "plugins": []}}))
        unmanaged = self.hud._agy_group_preview(str(self.project), "unmanaged")
        self.assertTrue(unmanaged["agy_plugins"]["warnings"])
        self.assertTrue(self.hud.assign_set_approved("unmanaged", str(self.project), unmanaged["fingerprint"], [])[0])
        before = self.plugins.read_text()
        managed = self.hud._agy_group_preview(str(self.project), "managed")
        self.assertTrue(next(x for x in managed["plan"]["files"] if x["path"] == ".agents/plugins.json")["blocked"])
        ok, reason = self.hud.assign_set_approved("managed", str(self.project), managed["fingerprint"], [])
        self.assertTrue(ok, reason)  # D4: Claude may apply; the blocked agy write is skipped.
        self.assertIn("agy settings not applied", reason)
        self.assertEqual(self.plugins.read_text(), before)

    def test_git_exclude_exact_ownership_and_worktree_union(self):
        # design-A §3: the shared block is the union, and unrelated user lines survive.
        self.run_git("config", "user.name", "Test")
        self.run_git("config", "user.email", "test@example.invalid")
        self.make(self.project / "README", "test\n")
        self.run_git("add", "README")
        self.run_git("commit", "-qm", "base")
        other = self.project.parent / "other"
        self.run_git("worktree", "add", "--detach", str(other))
        ident = self.hud._checkout_identity(str(self.project))
        other_ident = self.hud._checkout_identity(str(other))
        line = "/.agents/skills.json"
        self.make(self.skills, '{"exclude": ["outside"]}')
        self.make(other / ".agents/skills.json", '{"exclude": ["outside"]}')
        owned = {".agents/skills.json": {"file_created": True, "owned": ["outside"]}}
        a = {str(self.project): {**ident, "agy_excludes": [line], "agy": owned},
             str(other): {**other_ident, "agy_excludes": [line], "agy": owned}}
        self.hud._write_git_excludes(str(self.project), a, {})
        info = Path(ident["common_dir"]) / "info/exclude"
        body = info.read_text()
        self.assertEqual(body.count(line + "\n"), 1)
        body = body.replace(self.hud.GROUP_EXCLUDE_BLOCK[1], "/user-rule\n" + self.hud.GROUP_EXCLUDE_BLOCK[1])
        info.write_text(body + "/outside-rule\n")
        self.skills.unlink()
        b = {str(other): a[str(other)]}
        self.hud._write_git_excludes(str(self.project), b, a)
        self.assertIn(line + "\n", info.read_text())
        self.hud._write_git_excludes(str(self.project), {}, b)
        remaining = info.read_text()
        self.assertNotIn(line + "\n", remaining)
        self.assertIn("/user-rule\n", remaining)
        self.assertIn("/outside-rule\n", remaining)

    def test_approved_created_file_adds_and_removes_git_exclude(self):
        # design-A §3: only a newly created untracked HUD file gets a rule.
        self.make(self.home / ".agents/skills/outside/SKILL.md", "---\nname: outside\ndescription: x\n---\nbody\n")
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        preview = self.hud._agy_group_preview(str(self.project), "work")
        self.assertEqual(preview["plan"]["files"][0]["git_exclude"], "/.agents/skills.json")
        # 사용성 관찰 5: 공유 Git 규칙의 영향을 받는 체크아웃을 미리 보여 준다.
        self.assertEqual(preview["affected_worktrees"][".agents/skills.json"], [str(self.project)])
        ok, error = self.hud.assign_set_approved("work", str(self.project), preview["fingerprint"], [])
        self.assertTrue(ok, error)
        info = self.project / ".git/info/exclude"
        self.assertIn("/.agents/skills.json\n", info.read_text())
        self.run_git("check-ignore", ".agents/skills.json")
        preview = self.hud._agy_group_preview(str(self.project), "")
        ok, error = self.hud.assign_set_approved("", str(self.project), preview["fingerprint"], [])
        self.assertTrue(ok, error)
        self.assertFalse(self.skills.exists())
        self.assertNotIn("/.agents/skills.json\n", info.read_text())

    def test_symlink_git_exclude_is_ignored_when_no_rule_changes(self):
        # gap D8: an unrelated symlink must not prevent approved tracked-file writes.
        self.make(self.home / ".agents/skills/outside/SKILL.md", "---\nname: outside\ndescription: x\n---\nbody\n")
        self.make(self.skills, '{}\n')
        self.run_git("add", ".agents/skills.json")
        target = self.project.parent / "user-exclude"
        target.write_text("user-rule\n")
        info = self.project / ".git/info/exclude"
        info.unlink()
        info.symlink_to(target)
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        first = self.hud._agy_group_preview(str(self.project), "work")
        ok, error = self.hud.assign_set_approved("work", str(self.project), first["fingerprint"], [".agents/skills.json"])
        self.assertTrue(ok, error)
        off = self.hud._agy_group_preview(str(self.project), "")
        ok, error = self.hud.assign_set_approved("", str(self.project), off["fingerprint"], [".agents/skills.json"])
        self.assertTrue(ok, error)
        self.assertEqual(self.skills.read_bytes(), b'{}\n')
        self.assertEqual(target.read_text(), "user-rule\n")

    def test_existing_untracked_file_is_not_automatically_ignored(self):
        # design-A §3: an existing user file must remain a Git candidate.
        self.make(self.home / ".agents/skills/outside/SKILL.md", "---\nname: outside\ndescription: x\n---\nbody\n")
        self.make(self.skills, '{}')
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        preview = self.hud._agy_group_preview(str(self.project), "work")
        self.assertIsNone(preview["plan"]["files"][0]["git_exclude"])
        self.assertTrue(self.hud.assign_set_approved("work", str(self.project), preview["fingerprint"], [])[0])
        self.assertNotIn("/.agents/skills.json\n", (self.project / ".git/info/exclude").read_text())

    def test_other_checkout_user_file_prevents_automatic_exclude(self):
        # design-A §3: the shared Git rule must not hide another checkout's file.
        self.run_git("config", "user.name", "Test")
        self.run_git("config", "user.email", "test@example.invalid")
        self.make(self.project / "README", "test\n")
        self.run_git("add", "README")
        self.run_git("commit", "-qm", "base")
        other = self.project.parent / "other"
        self.run_git("worktree", "add", "--detach", str(other))
        self.make(other / ".agents/skills.json", '{"user": true}')
        self.make(self.home / ".agents/skills/outside/SKILL.md", "---\nname: outside\ndescription: x\n---\nbody\n")
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        preview = self.hud._agy_group_preview(str(self.project), "work")
        self.assertIsNone(preview["plan"]["files"][0]["git_exclude"])
        self.assertTrue(self.hud.assign_set_approved("work", str(self.project), preview["fingerprint"], [])[0])
        self.assertNotIn("/.agents/skills.json\n", (self.project / ".git/info/exclude").read_text())
        self.assertEqual((other / ".agents/skills.json").read_text(), '{"user": true}')

    def test_worktree_git_rule_lasts_until_last_owned_file_is_released(self):
        # design-A §3: common Git excludes are the union of active worktrees.
        self.run_git("config", "user.name", "Test")
        self.run_git("config", "user.email", "test@example.invalid")
        self.make(self.project / "README", "test\n")
        self.run_git("add", "README")
        self.run_git("commit", "-qm", "base")
        other = self.project.parent / "other"
        self.run_git("worktree", "add", "--detach", str(other))
        self.make(self.home / ".agents/skills/outside/SKILL.md", "---\nname: outside\ndescription: x\n---\nbody\n")
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        for project in (self.project, other):
            preview = self.hud._agy_group_preview(str(project), "work")
            ok, error = self.hud.assign_set_approved("work", str(project), preview["fingerprint"], [])
            self.assertTrue(ok, error)
        info = self.project / ".git/info/exclude"
        self.assertIn("/.agents/skills.json\n", info.read_text())
        preview = self.hud._agy_group_preview(str(self.project), "")
        self.assertTrue(self.hud.assign_set_approved("", str(self.project), preview["fingerprint"], [])[0])
        self.assertIn("/.agents/skills.json\n", info.read_text())
        preview = self.hud._agy_group_preview(str(other), "")
        self.assertTrue(self.hud.assign_set_approved("", str(other), preview["fingerprint"], [])[0])
        self.assertNotIn("/.agents/skills.json\n", info.read_text())

    def test_user_adopts_hud_created_file_and_git_rule_is_removed(self):
        # design-A §3: user content remains and the HUD-owned ignore is reclaimed.
        self.make(self.home / ".agents/skills/outside/SKILL.md", "---\nname: outside\ndescription: x\n---\nbody\n")
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        preview = self.hud._agy_group_preview(str(self.project), "work")
        self.assertTrue(self.hud.assign_set_approved("work", str(self.project), preview["fingerprint"], [])[0])
        self.skills.write_text('{"exclude": ["outside"], "user": true}')
        preview = self.hud._agy_group_preview(str(self.project), "")
        ok, error = self.hud.assign_set_approved("", str(self.project), preview["fingerprint"], [])
        self.assertTrue(ok, error)
        self.assertEqual(json.loads(self.skills.read_text()), {"user": True})
        self.assertNotIn("/.agents/skills.json\n", (self.project / ".git/info/exclude").read_text())

    def test_incomplete_git_exclude_block_is_preserved_and_reported(self):
        # design-A §3: do not consume user content when block markers are damaged.
        info = self.project / ".git/info/exclude"
        old = info.read_text() + self.hud.GROUP_EXCLUDE_BLOCK[0] + "/user-rule\n"
        info.write_text(old)
        self.make(self.home / ".agents/skills/outside/SKILL.md", "---\nname: outside\ndescription: x\n---\nbody\n")
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        preview = self.hud._agy_group_preview(str(self.project), "work")
        item = preview["plan"]["files"][0]
        self.assertIsNone(item["git_exclude"])
        self.assertIn("표시가 완전하지", item["git_exclude_note"])
        self.assertTrue(self.hud.assign_set_approved("work", str(self.project), preview["fingerprint"], [])[0])
        self.assertEqual(info.read_text(), old)

    def test_interrupted_git_exclude_commit_recovers_rule_and_file(self):
        # design-A §5: if assignment and disk both match after interruption,
        # finish the pending record rather than undoing the applied group.
        self.make(self.home / ".agents/skills/outside/SKILL.md", "---\nname: outside\ndescription: x\n---\nbody\n")
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        preview = self.hud._agy_group_preview(str(self.project), "work")
        original_write = self.hud.write_json
        def fail_finalize(path, data, **kwargs):
            if path == self.hud.SETS_FILE + ".restore" and data.get(str(self.project), {}).get("agy") and not data[str(self.project)].get("agy_pending"):
                raise OSError("interrupted restore record")
            return original_write(path, data, **kwargs)
        with patch.object(self.hud, "write_json", side_effect=fail_finalize):
            ok, error = self.hud.assign_set_approved("work", str(self.project), preview["fingerprint"], [])
        self.assertFalse(ok)
        self.assertIn("interrupted restore record", error)
        info = self.project / ".git/info/exclude"
        self.assertIn("/.agents/skills.json\n", info.read_text())
        self.assertEqual(self.hud._task_group_status(str(self.project))["agy_recovery"], "required")
        ok, error = self.hud.assign_set_approved("work", str(self.project), preview["fingerprint"], [])
        self.assertTrue(ok, error)
        self.assertTrue(self.skills.exists())
        self.assertIn("/.agents/skills.json\n", info.read_text())
        self.assertEqual(self.hud._task_group_status(str(self.project))["agy_recovery"], "none")
        off = self.hud._agy_group_preview(str(self.project), "")
        self.assertTrue(self.hud.assign_set_approved("", str(self.project), off["fingerprint"], [])[0])
        self.assertFalse(self.skills.exists())
        self.assertNotIn("/.agents/skills.json\n", info.read_text())

    def test_reapply_failure_still_rolls_back_even_if_group_name_matches(self):
        # design-A §5: failed Claude phase reverses this transaction even when
        # the group was already active before the reapply.
        self.make(self.home / ".agents/skills/one/SKILL.md", "---\nname: one\ndescription: x\n---\nbody\n")
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        with patch.object(self.hud, "link_dirs", return_value=[".claude/skills"]):
            first = self.hud._agy_group_preview(str(self.project), "work")
            self.assertTrue(self.hud.assign_set_approved("work", str(self.project), first["fingerprint"], [])[0])
            before = self.skills.read_bytes()
            self.make(self.home / ".agents/skills/two/SKILL.md", "---\nname: two\ndescription: x\n---\nbody\n")
            second = self.hud._agy_group_preview(str(self.project), "work")
            with patch.object(self.hud, "_set_plugins", return_value=(False, "switch failed")):
                ok, _ = self.hud.assign_set_approved("work", str(self.project), second["fingerprint"], [])
            self.assertFalse(ok)
            self.assertEqual(self.skills.read_bytes(), before)

    def test_new_user_file_after_preview_is_not_silently_hidden(self):
        # design-A §3: a concurrent file in another worktree must not be
        # hidden or falsely reported as covered by the approved preview.
        self.run_git("config", "user.name", "Test")
        self.run_git("config", "user.email", "test@example.invalid")
        self.make(self.project / "README", "test\n")
        self.run_git("add", "README")
        self.run_git("commit", "-qm", "base")
        other = self.project.parent / "other"
        self.run_git("worktree", "add", "--detach", str(other))
        self.make(self.home / ".agents/skills/outside/SKILL.md", "---\nname: outside\ndescription: x\n---\nbody\n")
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        preview = self.hud._agy_group_preview(str(self.project), "work")
        assign = self.hud._assign_set
        def concurrent(name, project, **kwargs):
            result = assign(name, project, **kwargs)
            self.make(other / ".agents/skills.json", '{"user": true}')
            return result
        with patch.object(self.hud, "_assign_set", side_effect=concurrent):
            ok, error = self.hud.assign_set_approved("work", str(self.project), preview["fingerprint"], [])
        self.assertTrue(ok)
        self.assertIn(str(other / ".agents/skills.json"), error)
        self.assertEqual((other / ".agents/skills.json").read_text(), '{"user": true}')
        self.assertNotIn("/.agents/skills.json\n", (self.project / ".git/info/exclude").read_text())
        self.assertEqual(self.hud._task_group_status(str(self.project))["agy_recovery"], "none")

    def test_agi_cells_follow_disk_ownership_and_pending_recovery(self):
        # design-A §6: older groups are read-only, user values are already
        # satisfied, owned values are automatic, removed values are missing,
        # and an interrupted change reports recovery needed.
        self.make(self.home / ".agents/skills/outside/SKILL.md", "---\nname: outside\ndescription: x\n---\nbody\n")
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        self.assertTrue(self.hud.assign_set("work", str(self.project))[0])
        def cells():
            return self.hud._agent_status_here(str(self.project))["cells"]["Antigravity"]
        self.assertEqual(cells()["exclude"], "approval")
        self.assertEqual(cells()["plugin"], "unmanaged")
        self.assertEqual(cells()["manual"], "unsupported")
        self.assertFalse(self.skills.exists())
        self.make(self.skills, '{"exclude": ["outside"]}')
        self.assertEqual(cells()["exclude"], "done")
        self.skills.unlink()
        preview = self.hud._agy_group_preview(str(self.project), "work")
        self.assertTrue(self.hud.assign_set_approved("work", str(self.project), preview["fingerprint"], [])[0])
        self.assertEqual(cells()["exclude"], "auto")
        self.skills.write_text('{"exclude": []}')
        self.assertEqual(cells()["exclude"], "missing")
        detail = self.hud._agent_status_here(str(self.project))["agy_detail"]["missing"]
        self.assertEqual(detail[0]["path"], ".agents/skills.json")
        self.assertEqual(detail[0]["names"], ["outside"])
        self.skills.write_text('{"exclude": ["outside"]}')
        preview = self.hud._agy_group_preview(str(self.project), "")
        with patch.object(self.hud, "_assign_set", side_effect=SystemExit("interrupted")):
            with self.assertRaises(SystemExit):
                self.hud.assign_set_approved("", str(self.project), preview["fingerprint"], [])
        self.assertEqual(cells()["exclude"], "recovery")

    def test_agi_plugin_cell_tracks_selection_and_exclude(self):
        # design-A §§1,6: explicit empty choice needs approval; a HUD-owned
        # exclusion is automatic and removing it is missing.
        self.make(self.home / ".gemini/config/plugins/zzplug/plugin.json", '{"name":"zzplug"}')
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": [], "agy_plugins": []}}))
        self.assertTrue(self.hud.assign_set("work", str(self.project))[0])
        def cell():
            return self.hud._agent_status_here(str(self.project))["cells"]["Antigravity"]["plugin"]
        self.assertEqual(cell(), "approval")
        preview = self.hud._agy_group_preview(str(self.project), "work")
        self.assertTrue(self.hud.assign_set_approved("work", str(self.project), preview["fingerprint"], [])[0])
        self.assertEqual(cell(), "auto")
        self.plugins.write_text('{"exclude": []}')
        self.assertEqual(cell(), "missing")

    def test_repo_off_preview_skips_checkouts_with_another_group(self):
        # design-A §4: repository OFF preview matches the checkouts that OFF can change.
        self.run_git("config", "user.name", "Test")
        self.run_git("config", "user.email", "test@example.invalid")
        self.make(self.project / "README", "test\n")
        self.run_git("add", "README")
        self.run_git("commit", "-qm", "base")
        other = self.project.parent / "other"
        self.run_git("worktree", "add", "--detach", str(other))
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}, "other": {"skills": [], "plugins": []}}))
        Path(self.hud.PROJECTS_FILE).write_text(json.dumps({str(self.project): 1}))
        self.assertTrue(self.hud.assign_set("work", str(self.project))[0])
        self.assertTrue(self.hud.assign_set("other", str(other))[0])
        with socketserver.ThreadingTCPServer(("127.0.0.1", 0), self.hud.Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                url = f"http://127.0.0.1:{server.server_address[1]}/api/agy-preview"
                data = json.dumps({"project": str(self.project), "group": "", "scope": "repo", "from_group": "work"}).encode()
                with urllib.request.urlopen(urllib.request.Request(url, data=data)) as response:
                    result = json.load(response)
            finally:
                server.shutdown()
                thread.join()
        self.assertEqual(result["previews"][str(other)]["skipped"], "other")
        self.assertIn("preview", result["previews"][str(self.project)])

    def test_user_path_exclude_is_satisfied_only_when_all_sources_are_covered(self):
        # design-A §1–2 and ACP measurement: a path rule hides only its own
        # source, so another same-name source can become visible.
        source = self.home / ".agents/skills/outside/SKILL.md"
        self.make(source, "---\nname: outside\ndescription: x\n---\nbody\n")
        self.make(self.skills, json.dumps({"exclude": ["/.agents/skills/outside"]}))
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        self.assertTrue(self.hud.assign_set("work", str(self.project))[0])
        preview = self.hud._agy_group_preview(str(self.project), "work")
        item = preview["plan"]["files"][0]
        self.assertEqual(item["added"], [])
        self.assertIn("outside", item["already"])
        self.assertEqual(self.hud._agent_status_here(str(self.project))["cells"]["Antigravity"]["exclude"], "done")
        second = self.home / ".gemini/config/skills/outside/SKILL.md"
        self.make(second, "---\nname: outside\ndescription: another\n---\nother\n")
        preview = self.hud._agy_group_preview(str(self.project), "work")
        self.assertEqual(preview["plan"]["files"][0]["added"], ["outside"])
        self.assertEqual(self.hud._agent_status_here(str(self.project))["cells"]["Antigravity"]["exclude"], "approval")

    def test_applied_agi_excludes_reach_inventory_status_and_tokens(self):
        # design-A §§1,6 and think-aloud B: after approval the excluded outside
        # name is not visible to agy, while equal group sources are not conflicts.
        selected = self.home / ".claude/skills/review/SKILL.md"
        twin = self.home / ".agents/skills/review/SKILL.md"
        outside = self.home / ".agents/skills/doc-polisher/SKILL.md"
        same = "---\nname: review\ndescription: review\n---\nbody\n"
        self.make(selected, same); self.make(twin, same)
        self.make(outside, "---\nname: doc-polisher\ndescription: doc\n---\nbody\n")
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": ["review"],
            "sources": {"review": str(selected.parent)}, "plugins": []}}))
        preview = self.hud._agy_group_preview(str(self.project), "work")
        self.assertFalse(preview["conflicts"])
        ok, error = self.hud.assign_set_approved("work", str(self.project), preview["fingerprint"], [])
        self.assertTrue(ok, error)
        index = self.hud._skill_root_index(str(self.project))
        doc = [hit for hit in index.values() if hit["name"] == "doc-polisher"]
        self.assertTrue(doc)
        self.assertTrue(all("Antigravity" not in hit["agents"] for hit in doc))
        self.assertNotIn("doc-polisher", self.hud._still_visible(str(self.project), self.hud.read_sets()["work"]).get("Antigravity", []))
        data = self.hud.collect_skills({"project_dir": str(self.project)})
        doc_skills = [sk for row in data["rows"] for sk in row["skills"] if sk["folder"] == "doc-polisher"]
        self.assertTrue(doc_skills)
        self.assertTrue(all("Antigravity" not in sk["agents"] for sk in doc_skills))
        self.assertEqual(self.hud._agent_status_here(str(self.project))["cells"]["Antigravity"]["exclude"], "auto")
        agy_names = {sk["folder"] for row in data["rows"] for sk in row["skills"] if "Antigravity" in sk["agents"]}
        self.assertNotIn("doc-polisher", agy_names)
        self.assertEqual(data["tokens"]["agents"]["Antigravity"]["skills"], len(agy_names))

    def test_agi_path_exclusion_falls_back_to_another_same_name_source(self):
        # controls.md B7: a path exclusion removes just that copy and the next
        # source is shown; other agents remain unaffected.
        project = self.project / ".agents/skills/shared/SKILL.md"
        global_md = self.home / ".agents/skills/shared/SKILL.md"
        self.make(project, "---\nname: shared\ndescription: project\n---\nproject\n")
        self.make(global_md, "---\nname: shared\ndescription: global\n---\nglobal\n")
        self.make(self.skills, json.dumps({"exclude": ["/project/.agents/skills/shared"]}))
        hits = [v for v in self.hud._skill_root_index(str(self.project)).values() if v["name"] == "shared"]
        visible = [v for v in hits if "Antigravity" in v["agents"]]
        self.assertEqual([os.path.realpath(v["path"]) for v in visible], [str(global_md)])
        self.assertTrue(any("Codex" in v["agents"] and v["real"] == str(project) for v in hits))

    def test_agi_excluded_plugin_skill_leaves_inventory(self):
        # design-A §1 and ACP measurement: plugins.json exclusion hides plugin
        # skills even though skills.json name exclusions do not.
        plugin = self.home / ".gemini/config/plugins/zzplug"
        self.make(plugin / "plugin.json", '{"name":"zzplug"}')
        self.make(plugin / "skills/plugskill/SKILL.md", "---\nname: plugskill\ndescription: x\n---\nbody\n")
        before = self.hud._skill_root_index(str(self.project))
        self.assertTrue(any(v["name"] == "plugskill" and "Antigravity" in v["agents"] for v in before.values()))
        self.make(self.plugins, '{"exclude": ["zzplug"]}')
        after = self.hud._skill_root_index(str(self.project))
        self.assertFalse(any(v["name"] == "plugskill" and "Antigravity" in v["agents"] for v in after.values()))

    def test_unhideable_outside_skills_report_partial_with_names(self):
        # gap D7: CLI-global and enabled plugin skills remain visible, so the cell is partial.
        self.make(self.home / ".gemini/antigravity-cli/skills/cli-skill/SKILL.md", "---\nname: cli-skill\ndescription: x\n---\nbody\n")
        self.make(self.home / ".gemini/config/plugins/zzplug/plugin.json", '{"name":"zzplug"}')
        self.make(self.home / ".gemini/config/plugins/zzplug/skills/plug-skill/SKILL.md", "---\nname: plug-skill\ndescription: x\n---\nbody\n")
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": [], "agy_plugins": None}}))
        preview = self.hud._agy_group_preview(str(self.project), "work")
        self.assertTrue(self.hud.assign_set_approved("work", str(self.project), preview["fingerprint"], [])[0])
        status = self.hud._agent_status_here(str(self.project))
        self.assertEqual(status["cells"]["Antigravity"]["exclude"], "partial")
        self.assertEqual({item["name"] for item in status["agy_detail"]["unhideable"]}, {"cli-skill", "plug-skill"})

    def test_same_name_conflict_uses_measured_source_priority(self):
        # gap D12, ACP measurement: project source wins over ~/.agents source.
        project = self.project / ".agents/skills/shared/SKILL.md"
        global_skill = self.home / ".agents/skills/shared/SKILL.md"
        self.make(project, "---\nname: shared\ndescription: project\n---\nproject\n")
        self.make(global_skill, "---\nname: shared\ndescription: global\n---\nglobal\n")
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": ["shared"],
            "sources": {"shared": str(project.parent)}, "plugins": []}}))
        preview = self.hud._agy_group_preview(str(self.project), "work")
        self.assertTrue(preview["conflicts"])
        self.assertTrue(self.hud.assign_set_approved("work", str(self.project), preview["fingerprint"], [])[0])
        cells = self.hud._agent_status_here(str(self.project))["cells"]["Antigravity"]
        self.assertNotEqual(cells["exclude"], "missing")
        self.assertNotEqual(cells["visible"], "missing")
        # Built-in precedence is not covered by the measurement; avoid claiming a winner.
        self.make(self.home / ".gemini/antigravity-cli/builtin/skills/shared/SKILL.md",
                  "---\nname: shared\ndescription: builtin\n---\nbuiltin\n")
        cells = self.hud._agent_status_here(str(self.project))["cells"]["Antigravity"]
        self.assertEqual(cells["exclude"], "unknown")

    def test_user_path_exclusion_requires_component_boundary(self):
        # gap D13: a suffix inside a folder name is not the same path.
        md = self.project / ".agents/skills/notother/SKILL.md"
        self.make(md, "---\nname: outside\ndescription: x\n---\nbody\n")
        self.make(self.skills, json.dumps({"exclude": ["agents/skills/notother"]}))
        rows = self.hud._skill_root_index(str(self.project)).values()
        self.assertTrue(any(row["name"] == "notother" and "Antigravity" in row["agents"] for row in rows))
        plan = self.hud._agy_exclude_plan(str(self.project), {"skills": [], "agy_plugins": None},
            {"skills": ["outside"], "plugins": [], "skill_paths": {"outside": [str(md.parent)]}}, kinds=["skills"])
        self.assertIn("outside", plan["files"][0]["added"])

    def test_excluded_group_skill_is_reported_missing_instead_of_needing_command(self):
        # design-A §6: an excluded group source is not shown in the next agy session.
        source = self.project / ".agents/skills/selected/SKILL.md"
        self.make(source, "---\nname: selected\ndescription: x\n---\nbody\n")
        self.make(self.skills, '{"exclude": ["selected"]}')
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": ["selected"],
            "sources": {"selected": str(source.parent)}, "plugins": []}}))
        self.assertTrue(self.hud.assign_set("work", str(self.project))[0])
        status = self.hud._agent_status_here(str(self.project))
        self.assertIn("selected", status["disk_outcome"]["Antigravity"]["missing"])
        self.assertEqual(status["cells"]["Antigravity"]["visible"], "missing")

    def test_absent_and_approval_and_release(self):
        # design-A §2: only create when needed and delete HUD-created empty files.
        plan = self.plan()
        self.assertFalse(self.apply(plan)[0])
        self.assertFalse(self.skills.exists())
        self.assertTrue(self.apply(plan, approved=True)[0])
        self.assertEqual(json.loads(self.skills.read_text())["exclude"], ["outside"])
        self.assertEqual(json.loads(self.plugins.read_text())["exclude"], ["off-plugin"])
        self.assertTrue(self.hud._agy_exclude_release(str(self.project), approved=True)[0])
        self.assertFalse(self.skills.exists())
        self.assertFalse(self.plugins.exists())

    def test_created_agy_settings_respect_umask_and_existing_file_mode(self):
        # gap D14: new team files use normal umask; existing file permissions stay unchanged.
        old = os.umask(0o022)
        try:
            self.make(self.plugins, '{}')
            self.plugins.chmod(0o640)
            self.assertTrue(self.apply(self.plan(), approved=True)[0])
            self.assertEqual(self.skills.stat().st_mode & 0o777, 0o644)
            self.assertEqual(self.plugins.stat().st_mode & 0o777, 0o640)
        finally:
            os.umask(old)

    def test_release_removes_only_hud_created_empty_agents_directory(self):
        # gap D14: remove an empty directory made by HUD; keep a pre-existing one.
        self.assertFalse((self.project / ".agents").exists())
        self.assertTrue(self.apply(approved=True)[0])
        self.assertTrue(self.hud._agy_exclude_release(str(self.project), approved=True)[0])
        self.assertFalse((self.project / ".agents").exists())
        (self.project / ".agents").mkdir()
        self.assertTrue(self.apply(approved=True)[0])
        self.assertTrue(self.hud._agy_exclude_release(str(self.project), approved=True)[0])
        self.assertTrue((self.project / ".agents").is_dir())

    def test_release_restores_original_json_bytes(self):
        # gap D5: user formatting, CRLF and absence of final newline survive apply/OFF.
        original = b'{\r\n    "other": 1,\r\n    "exclude": ["user"]\r\n}'
        self.skills.parent.mkdir(parents=True)
        self.skills.write_bytes(original)
        self.make(self.home / ".agents/skills/outside/SKILL.md", "---\nname: outside\ndescription: x\n---\nbody\n")
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        first = self.hud._agy_group_preview(str(self.project), "work")
        self.assertTrue(self.hud.assign_set_approved("work", str(self.project), first["fingerprint"], [])[0])
        off = self.hud._agy_group_preview(str(self.project), "")
        self.assertTrue(self.hud.assign_set_approved("", str(self.project), off["fingerprint"], [])[0])
        self.assertEqual(self.skills.read_bytes(), original)

    def test_tracked_file_requires_separate_approval(self):
        # isol decision, design-A §3: each tracked file requires explicit approval.
        self.make(self.skills, '{"exclude": ["user"], "other": 1}\n')
        self.make(self.plugins, '{}\n')
        self.run_git("add", ".agents/skills.json", ".agents/plugins.json")
        original = self.skills.read_text(), self.plugins.read_text()
        plan = self.plan()
        self.assertFalse(self.apply(plan, approved=True, approved_paths=[".agents/skills.json"])[0])
        self.assertEqual((self.skills.read_text(), self.plugins.read_text()), original)
        self.assertTrue(self.apply(plan, approved=True, approved_paths=[".agents/skills.json", ".agents/plugins.json"])[0])
        self.assertEqual(json.loads(self.skills.read_text()), {"exclude": ["user", "outside"], "other": 1})
        self.assertTrue(self.hud._agy_exclude_release(str(self.project), approved=True,
                        approved_paths=[".agents/skills.json", ".agents/plugins.json"])[0])
        self.assertEqual(json.loads(self.skills.read_text()), {"exclude": ["user"], "other": 1})
        self.assertEqual(json.loads(self.plugins.read_text()), {})

    def test_owned_switch_preserves_user_order_and_existing_exclude(self):
        # design-A §§1–2: user-owned names survive and group transitions remove only HUD-owned names.
        self.make(self.skills, '{"before": 1, "exclude": ["user", "outside"], "after": 2}')
        self.assertTrue(self.apply(approved=True)[0])
        changed = {"skills": ["outside"], "agy_plugins": ["off-plugin"]}
        self.assertTrue(self.apply(self.plan(group=changed), approved=True)[0])
        data = json.loads(self.skills.read_text())
        self.assertEqual(list(data), ["before", "exclude", "after"])
        self.assertEqual(data["exclude"], ["user", "outside", "inside"])
        self.assertTrue(self.hud._agy_exclude_release(str(self.project), approved=True)[0])
        self.assertEqual(json.loads(self.skills.read_text())["exclude"], ["user", "outside"])

    def test_block_bad_files_without_writes(self):
        # design-A §2: invalid JSON, schema, duplicate values or links stop before any write.
        for text in ('{', '{"exclude": 3}', '{"exclude": ["x", "x"]}', '{"a": 1, "a": 2}'):
            with self.subTest(text=text):
                self.make(self.skills, text)
                plan = self.plan()
                self.assertTrue(plan["files"][0]["blocked"])
                self.assertFalse(self.apply(plan, approved=True)[0])
                self.assertEqual(self.skills.read_text(), text)
                self.assertFalse(self.plugins.exists())
        self.skills.unlink()
        target = self.home / "target.json"
        target.write_text('{}')
        self.skills.symlink_to(target)
        self.assertTrue(self.plan()["files"][0]["blocked"])
        self.assertFalse(self.apply(approved=True)[0])
        self.assertEqual(target.read_text(), '{}')

    def test_plan_stale_and_ambiguous_names(self):
        # design-A §§1,3: same-name sources cannot be excluded; changed plans need new preview.
        group = {"skills": ["inside"], "agy_plugins": [], "ambiguous_skills": ["outside"]}
        plan = self.plan(group=group)
        self.assertTrue(plan["files"][0]["reasons"])
        self.assertNotIn("outside", plan["files"][0]["added"])
        self.make(self.skills, '{"changed": true}')
        self.assertFalse(self.apply(plan, approved=True)[0])
        self.assertEqual(self.skills.read_text(), '{"changed": true}')

    def test_partial_release_leaves_damaged_file_record(self):
        # design-A §2: a damaged file does not prevent safe restoration of other files.
        self.assertTrue(self.apply(approved=True)[0])
        self.skills.write_text("{")
        ok, error = self.hud._agy_exclude_release(str(self.project), approved=True)
        self.assertFalse(ok, error)
        self.assertEqual(self.skills.read_text(), "{")
        self.assertFalse(self.plugins.exists())
        record = json.loads(Path(self.hud.SETS_FILE + ".restore").read_text())[str(self.project)]
        self.assertIn(".agents/skills.json", record["agy"])
        self.assertNotIn(".agents/plugins.json", record["agy"])

    def test_interrupted_recovery_keeps_user_edit(self):
        # design-A §5: a third value survives and recovery remains pending.
        plan = self.plan()
        replace = self.hud._replace_text
        def interfere(path, text, **kwargs):
            if path == str(self.plugins) and text is not None:
                self.skills.write_text('{"exclude": ["user edit"]}')
                raise OSError("interrupted")
            return replace(path, text, **kwargs)
        with patch.object(self.hud, "_replace_text", side_effect=interfere):
            ok, error = self.apply(plan, approved=True)
        self.assertFalse(ok)
        self.assertIn("recovery required", error)
        self.assertEqual(json.loads(self.skills.read_text())["exclude"], ["user edit"])
        self.assertIn("agy_pending", json.loads(Path(self.hud.SETS_FILE + ".restore").read_text())[str(self.project)])
        self.assertFalse(self.hud._agy_exclude_recover(str(self.project))[0])

    def test_process_interruption_leaves_recoverable_record(self):
        # design-A §5: pending record survives a process interruption and retry restores prior files.
        plan = self.plan()
        replace = self.hud._replace_text
        def stop(path, text, **kwargs):
            if path == str(self.plugins) and text is not None:
                raise SystemExit("simulated process exit")
            return replace(path, text, **kwargs)
        with patch.object(self.hud, "_replace_text", side_effect=stop):
            with self.assertRaises(SystemExit):
                self.apply(plan, approved=True)
        self.assertTrue(self.skills.exists())
        with self.assertRaisesRegex(ValueError, "recovery required"):
            self.plan()
        self.assertTrue(self.hud._agy_exclude_recover(str(self.project))[0])
        self.assertFalse(self.skills.exists())
        self.assertTrue(self.apply(approved=True)[0])

    def test_no_plugin_selection_releases_prior_ownership(self):
        # gap D6: changing to an unmanaged group releases the earlier HUD exclusion.
        self.assertTrue(self.apply(approved=True)[0])
        plan = self.plan(group={"skills": ["inside"]})
        plugin = plan["files"][1]
        self.assertNotIn("off-plugin", plugin["value"])
        self.assertTrue(plugin["reasons"])
        self.assertTrue(self.apply(plan, approved=True)[0])
        self.assertFalse(self.plugins.exists())

    def test_failed_second_write_rolls_back(self):
        # design-A §5: rollback only this transaction's writes after an interruption.
        plan = self.plan()
        replace = self.hud._replace_text
        def fail_second(path, text, **kwargs):
            if path == str(self.plugins) and text is not None:
                raise OSError("injected failure")
            return replace(path, text, **kwargs)
        with patch.object(self.hud, "_replace_text", side_effect=fail_second):
            ok, error = self.apply(plan, approved=True)
        self.assertFalse(ok, error)
        self.assertFalse(self.skills.exists())
        self.assertFalse(self.plugins.exists())
        self.assertTrue(self.apply(approved=True)[0])


if __name__ == "__main__":
    unittest.main()
