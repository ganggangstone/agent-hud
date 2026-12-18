"""Save selected Claude switches and the actual skill source, then apply them elsewhere."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("hud", ROOT / "server.py")
hud = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(hud)


def skill(directory, content, name=None):
    directory.mkdir(parents=True)
    (directory / "SKILL.md").write_text(f"---\nname: {name or directory.name}\ndescription: {content}\n---\n")
    return directory


def main():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        home, data, a, b = (root / name for name in ("home", "data", "a", "b"))
        for folder in (home, data, a, b):
            folder.mkdir()
        hud.HOME = str(home)
        hud.CLAUDE_DIR = str(home / ".claude")
        hud.MODES_FILE = str(data / "modes.json")
        hud.SETS_FILE = str(data / "project-sets.json")
        hud.LINK_DIRS_FILE = str(data / "link-dirs.json")
        hud.PROJECTS_FILE = str(data / "projects.json")
        hud.write_json(hud.PROJECTS_FILE, {str(a): 1, str(b): 2})

        # Codex and Claude see different sources under the same folder name.
        skill(a / ".agents/skills/review", "Codex copy")
        actual = skill(root / "originals/review-source", "Claude copy", name="review-declared")
        shown = a / ".claude/skills/review"
        shown.parent.mkdir(parents=True)
        shown.symlink_to(actual)
        skill(home / ".claude/skills/keep", "Always")
        skill(home / ".claude/skills/omit", "Excluded")
        plugins = home / ".claude/plugins"
        plugins.mkdir()
        hud.write_json(str(plugins / "installed_plugins.json"), {"plugins": {"a@m": [], "b@m": []}})
        a_local = a / hud.LOCAL_SETTINGS
        a_local.write_text(json.dumps({
            "enabledPlugins": {"a@m": True, "b@m": False},
            "skillOverrides": {"review": "user-invocable-only", "omit": "off"},
        }))
        # 처음 시작의 현재 스위치 저장은 켜진 스킬이 실제 구성원에 들어간다.
        # 사용성 관찰 단계 4: 저장 전 목록은 실제 저장되는 스킬을 보여 준다.
        shown = hud.collect_skills({"project_dir": str(a)})["snapshot_current_skills"]
        ok, error = hud.snapshot_group("First", str(a), require_members=True)
        assert ok, error
        assert "keep" in hud.read_sets()["First"]["skills"]
        assert set(shown) == set(hud.read_sets()["First"]["skills"]), shown
        empty = root / "empty"; empty.mkdir()
        # 전역 스킬이 없는 경우에도 빈 그룹을 저장하지 않는다.
        old_home, old_claude = hud.HOME, hud.CLAUDE_DIR
        hud.HOME, hud.CLAUDE_DIR = str(empty), str(empty / ".claude")
        try:
            ok, error = hud.snapshot_group("Empty", str(empty), require_members=True)
            assert not ok and "Empty" not in hud.read_sets(), error
        finally:
            hud.HOME, hud.CLAUDE_DIR = old_home, old_claude
        before = a_local.read_bytes()
        assert hud.snapshot_group("Snapshot", str(a))[0]
        expected = {"plugins": ["a@m"], "skills": ["keep", "review"], "manual": ["review"],
                    "sources": {"keep": str(home / ".claude/skills/keep"), "review": str(actual)}}
        assert hud.read_sets()["Snapshot"] == expected, hud.read_sets()
        assert a_local.read_bytes() == before
        # 상태 응답에 안내 값이 있고 정상 키를 쓰는 활동 DB와 에이전트 설정을 바꾸지 않는다.
        from hud_activity.cli import Store, project_key
        original_tool_dir = hud.TOOL_DIR
        hud.TOOL_DIR = str(data)
        try:
            store = Store(data); store.set_enabled(project_key(str(a)), "claude", True)
            db_before = store.path.read_bytes()
            state = hud.build_state(str(a))
            assert state["onboarding"]["project_count"] == 2
            assert state["onboarding"]["group_count"] >= 1
            assert state["onboarding"]["enabled_skills"] > 0
            assert store.path.read_bytes() == db_before and a_local.read_bytes() == before
        finally:
            hud.TOOL_DIR = original_tool_dir
        assert not hud.snapshot_group("Snapshot", str(b))[0]
        assert hud.read_sets()["Snapshot"] == expected

        # Shared descriptions do not imply shared reference files or a single source.
        twin_claude = skill(a / ".claude/skills/twin", "Same summary")
        twin_codex = skill(a / ".agents/skills/twin", "Same summary")
        (twin_claude / "example.txt").write_text("Claude example")
        (twin_codex / "example.txt").write_text("Codex example")
        options = hud.collect_skills({"project_dir": str(a)})["project_skill_options"]
        assert {v["source"] for v in options["twin"]} == {str(twin_claude), str(twin_codex)}
        assert not hud.snapshot_group("Same description", str(a), project_only=True, selected_skills=["twin"])[0]
        (twin_claude / "SKILL.md").unlink()
        (twin_codex / "SKILL.md").unlink()
        ok, error = hud.assign_set("Snapshot", str(b))
        assert ok, error
        assert (b / ".claude/skills/review").resolve() == actual
        assert (b / ".agents/skills/review").resolve() == actual
        assert json.loads((b / hud.LOCAL_SETTINGS).read_text()) == json.loads(before)

        env = dict(os.environ, HOME=str(home), AGENT_HUD_HOME=str(data), CODEX_HOME=str(root / "codex-home"))
        env.pop("CLAUDE_HUD_DISABLE", None)
        run = subprocess.run([sys.executable, str(ROOT / "server.py"), "groups", "save", "CLI", str(a)],
                             env=env, capture_output=True, text=True, timeout=20)
        assert run.returncode == 0, run.stderr
        assert hud.read_sets()["CLI"] == expected
        codex_only = skill(a / ".codex/skills/outline", "Project-original Codex skill")
        assert not hud.snapshot_group("Conflicting", str(a), project_only=True)[0]
        assert "Conflicting" not in hud.read_sets()
        assert not hud.snapshot_group("Invalid", str(a), project_only=True, selected_skills=["not-present"])[0]
        external_md = root / "separate-skill-file.md"
        (codex_only / "SKILL.md").rename(external_md)
        (codex_only / "SKILL.md").symlink_to(external_md)
        before_drift = Path(hud.MODES_FILE).read_bytes()
        assert not hud.snapshot_group("Wrong source", str(a), project_only=True,
                                      selected_skills={"outline": str(root / "other-outline")})[0]
        assert Path(hud.MODES_FILE).read_bytes() == before_drift
        ok, error = hud.snapshot_group("Selected", str(a), project_only=True, selected_skills={"outline": str(codex_only)},
                                       instructions="Write a focused outline.")
        assert ok, error
        selected = hud.read_sets()["Selected"]
        assert selected == {"plugins": [], "skills": ["outline"], "project_only": True,
                            "sources": {"outline": str(codex_only)}, "instructions": "Write a focused outline."}
        conflicting_target = root / "occupied"
        copied_outline = conflicting_target / ".agents/skills/outline"
        copied_outline.mkdir(parents=True)
        (copied_outline / "SKILL.md").write_bytes(external_md.read_bytes())
        (copied_outline / "reference.txt").write_text("Different references")
        ok, error = hud.assign_set("Selected", str(conflicting_target))
        assert not ok and "different folder" in error
        assert not (conflicting_target / "AGENTS.md").exists()
        assert not (conflicting_target / ".claude").exists()
        assert str(conflicting_target) not in hud.read_json(hud.SETS_FILE)
        check_project = root / "verify"
        check_project.mkdir()
        preexisting = check_project / ".claude/skills/outline"
        preexisting.parent.mkdir(parents=True)
        preexisting.symlink_to(codex_only)
        ok, error = hud.assign_set("Selected", str(check_project))
        assert ok, error
        panels = hud.build_state(str(check_project))["panels"]
        result = next(g["disk_outcome"] for p in panels if "groups" in p for g in p["groups"] if g["assigned"])
        assert result == {"Codex": {"expected": 1, "found": 1, "skills_expected": 1, "skills_found": 1, "missing": [], "instructions": True},
                          "Claude Code": {"expected": 1, "found": 1, "skills_expected": 1, "skills_found": 1, "missing": [], "instructions": True},
                          # 링크 대상이 프로젝트 밖이라 agy 는 --add-dir 로 띄워야 읽는다(agy 1.5.32 ACP 실측)
                          # SKILL.md 가 추가 폴더(링크 대상의 부모) 밖을 가리키므로 그 폴더만 주는 명령으로는 읽힌다고 안내할 수 없다(실측 없음)
                          "Antigravity": {"expected": 1, "found": 0, "skills_expected": 1, "skills_found": 0, "missing": ["outline"], "needs_dir": [],
                                          "add_dirs": [], "instructions": True}}, result
        instructions = check_project / "AGENTS.md"
        clean_instructions = instructions.read_bytes()
        instructions.write_bytes(clean_instructions + clean_instructions)
        broken_panels = hud.build_state(str(check_project))["panels"]
        broken = next(g for p in broken_panels if "groups" in p for g in p["groups"] if g["assigned"])
        assert broken["status"]["instructions"] == "conflict"
        assert all(not v["instructions"] for v in broken["disk_outcome"].values())
        instructions.write_bytes(clean_instructions)
        (check_project / ".agents/skills/outline").unlink()
        panels = hud.build_state(str(check_project))["panels"]
        result = next(g["disk_outcome"] for p in panels if "groups" in p for g in p["groups"] if g["assigned"])
        assert result["Codex"]["missing"] == ["outline"]
        assert result["Claude Code"]["found"] == 1
        assert result["Antigravity"]["missing"] == ["outline"] and result["Antigravity"]["needs_dir"] == []
        assert hud.assign_set("", str(check_project))[0]
        assert preexisting.is_symlink(), "project snapshots retain links they did not create"
        recovery = root / "recovery"
        recovery.mkdir()
        assert hud.assign_set("Selected", str(recovery))[0]
        claude_link = recovery / ".claude/skills/outline"
        claude_link.unlink()

        def recovery_actions():
            panels = hud.build_state(str(recovery))["panels"]
            return next(g["setup_actions"] for p in panels if "groups" in p
                        for g in p["groups"] if g["name"] == "Selected")

        assert recovery_actions()["outline"] == {"kind": "share", "source": str(codex_only)}
        other_codex = skill(recovery / ".codex/skills/outline", "Codex-only conflicting source")
        assert recovery_actions()["outline"] == {
            "kind": "compare", "source": str(codex_only), "alternatives": [str(other_codex)]}
        (other_codex / "SKILL.md").unlink()
        assert hud.set_link_dirs(str(recovery), [".agents/skills"])[0]
        assert recovery_actions()["outline"] == {"kind": "enable_claude", "source": str(codex_only)}
        assert hud.set_link_dirs(str(recovery), hud.GROUP_LINK_DIRS)[0]
        skill(claude_link, "A different source")
        assert recovery_actions()["outline"] == {
            "kind": "compare", "source": str(codex_only), "alternatives": [str(claude_link)]}
        share_target = root / "share"
        share_target.mkdir()
        keep_source = home / ".claude/skills/keep"
        assert not hud._share_selected_skill(str(share_target), "keep", str(root / "old-keep"))[0]
        assert not list(share_target.iterdir())
        occupying = skill(share_target / ".agents/skills/keep", "Existing user file")
        assert not hud._share_selected_skill(str(share_target), "keep", str(keep_source))[0]
        assert not (share_target / ".claude/skills/keep").exists()
        assert (occupying / "SKILL.md").is_file()
        assert hud._share_selected_skill(str(share_target), "omit", str(home / ".claude/skills/omit"))[0]
        assert (share_target / ".agents/skills/omit").is_symlink()
        revision_project = root / "revision"
        revision_project.mkdir()
        settings = revision_project / hud.LOCAL_SETTINGS
        settings.parent.mkdir()
        initial = {"enabledPlugins": {"a@m": False, "b@m": True}, "skillOverrides": {"keep": "off"}}
        hud.write_json(str(settings), initial)
        assert hud.assign_set("Snapshot", str(revision_project))[0]
        status = lambda: hud._task_group_status(str(revision_project))
        assert status()["definition"] == "current"
        assert hud.modify_group("manual", "Snapshot", "keep", "skill")[0]
        assert status()["definition"] == "stale"
        assert hud.assign_set("Snapshot", str(revision_project))[0]
        assert status()["definition"] == "current"
        assert hud.skill_overrides(str(revision_project))[0]["keep"] == "user-invocable-only"
        assert hud.modify_group("add", "Snapshot", "b@m", "plugin")[0]
        assert status()["definition"] == "stale"
        assert hud.modify_group("remove", "Snapshot", "keep", "skill")[0]
        assert status()["definition"] == "stale"
        previous = hud._set_plugins
        hud._set_plugins = lambda *a: (False, "simulated write error")
        try:
            assert not hud.assign_set("Snapshot", str(revision_project))[0]
            assert status()["definition"] == "stale" and status()["last_apply"] == "partial"
        finally:
            hud._set_plugins = previous
        assert hud.assign_set("Snapshot", str(revision_project))[0]
        assert status()["definition"] == "current"
        assert hud.modify_group("instructions", "Snapshot", "Revised task instructions.")[0]
        assert status()["definition"] == "stale" and status()["instructions"] == "pending"
        assert hud.assign_set("Snapshot", str(revision_project))[0]
        restore_path = hud.SETS_FILE + ".restore"
        restore = hud.read_json(restore_path)
        del restore[str(revision_project)]["applied_definition"]
        hud.write_json(restore_path, restore)
        assert status()["definition"] == "unknown" and status()["instructions"] == "applied"
        assert hud.assign_set("Snapshot", str(revision_project))[0]
        assert status()["definition"] == "current"
        assert hud.assign_set("", str(revision_project))[0]
        assert hud.read_json(str(settings)) == initial
        print("PASS")


if __name__ == "__main__":
    main()
