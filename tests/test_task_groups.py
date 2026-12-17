"""Check work instructions, link ownership and MCP operations against isolated project files."""
import concurrent.futures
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


def check(result):
    ok, err = result
    assert ok, err


def main():
    with tempfile.TemporaryDirectory() as path:
        root = Path(path)
        data = root / "data"
        data.mkdir()
        hud.HOME = str(root / "home")
        hud.CLAUDE_DIR = str(root / "home/.claude")
        hud.MANAGED_SETTINGS = str(root / "managed-settings.json")
        hud.MODES_FILE = str(data / "modes.json")
        hud.SETS_FILE = str(data / "project-sets.json")
        hud.PROJECTS_FILE = str(data / "projects.json")
        hud.LINK_DIRS_FILE = str(data / "link-dirs.json")
        hud._codex_config = lambda: {}
        project = root / "project"
        project.mkdir()
        proj = str(project)
        Path(hud.PROJECTS_FILE).write_text(json.dumps({proj: 1}))
        Path(hud.CLAUDE_DIR).mkdir(parents=True)

        agents = project / "AGENTS.md"
        claude = project / "CLAUDE.md"
        rule = project / hud.CLAUDE_GROUP_RULE
        agents.write_bytes(b"Base user instruction.\r\n")
        claude.write_text("@AGENTS.md\n")
        check(hud.modify_group("instructions", "hack", "Hack task instruction"))
        assert not hud._mcp_get_active_task_group(proj)["task_group"]
        assert len(hud._mcp_list_task_groups()["task_groups"]) == 1
        result = hud._mcp_set_active_task_group(proj, "hack")
        assert result["ok"] and result["instructions"] == "applied", result
        assert agents.read_text().count("Hack task instruction") == 1
        assert hud.session_instructions(proj)["Claude Code"].count(os.path.realpath(agents)) == 1
        assert not rule.exists(), "Claude already reads this AGENTS.md import"
        check(hud.assign_set("hack", proj))
        assert agents.read_text().count("Hack task instruction") == 1

        check(hud.modify_group("instructions", "hack", "Edited instructions"))
        assert "Edited instructions" not in agents.read_text()
        assert hud._mcp_get_active_task_group(proj)["instructions"] == "pending"
        check(hud.assign_set("hack", proj))
        assert "Edited instructions" in agents.read_text()
        agents.write_bytes(agents.read_bytes() + b"User added a footer.\r\n")
        result = hud._mcp_set_active_task_group(proj, None)
        assert result["ok"] and result["last_apply"] == "off", result
        assert agents.read_bytes() == b"Base user instruction.\r\nUser added a footer.\r\n"

        override = project / "AGENTS.override.md"
        override.touch()
        check(hud.assign_set("hack", proj))
        assert "Edited instructions" in override.read_text()
        assert "Edited instructions" in rule.read_text()
        assert os.path.realpath(override) in hud.session_instructions(proj)["Codex"]
        edited = override.read_text().replace("Edited instructions", "User edit inside managed text")
        override.write_text(edited)
        ok, err = hud.assign_set("", proj)
        assert not ok and "changed outside" in err, err
        assert override.read_text() == edited
        override.write_text(edited.replace("User edit inside managed text", "Edited instructions"))
        check(hud.assign_set("", proj))
        assert not rule.exists() and override.read_text() == "", "restore the existing empty override"
        override.unlink()

        # A dangling Claude import resolves when applying creates AGENTS.md, with no duplicate rule.
        agents.unlink()
        check(hud.assign_set("hack", proj))
        assert agents.exists() and not rule.exists()
        check(hud.assign_set("", proj))
        assert not agents.exists()

        # An instruction-only group must remain available for OFF after saving an empty draft.
        check(hud.assign_set("hack", proj))
        check(hud.modify_group("instructions", "hack", ""))
        assert "hack" in hud.read_sets()
        assert hud._mcp_get_active_task_group(proj)["instructions"] == "pending"
        check(hud.assign_set("", proj))
        assert not agents.exists()
        check(hud.modify_group("instructions", "hack", "Hack task instruction"))

        # Detect a project setting that would select a different file or truncate text.
        codex_dir = project / ".codex"
        codex_dir.mkdir()
        config = codex_dir / "config.toml"
        config.write_text('project_doc_fallback_filenames = ["GUIDE.md"]\n')
        assert not hud.assign_set("hack", proj)[0] and not agents.exists()
        config.unlink()
        hud._codex_config = lambda: {"project_doc_max_bytes": 12}
        ok, err = hud.assign_set("hack", proj)
        assert not ok and "byte limit" in err and not agents.exists()
        hud._codex_config = lambda: {}

        # The dedicated source directory is discoverable by HUD, without adding it to agent roots.
        source = project / hud.GROUP_SKILL_SOURCE / "hack-skill"
        source.mkdir(parents=True)
        (source / "SKILL.md").write_text("---\nname: hack-skill\ndescription: task test\n---\n")
        assert "hack-skill" in hud.skill_candidates()
        assert not any(hit["name"] == "hack-skill" for hit in hud._skill_root_index(proj).values())
        check(hud.modify_group("add", "hack", "hack-skill", "skill", str(source)))
        project_links = project / ".agents/skills"
        project_links.mkdir(parents=True)
        dst = project_links / "hack-skill"
        dst.mkdir()
        (dst / "SKILL.md").write_text("different existing skill")
        ok, err = hud.assign_set("hack", proj)
        assert not ok and "different folder" in err and not agents.exists(), err
        (dst / "SKILL.md").unlink()
        dst.rmdir()
        dst.symlink_to(source)
        claude_link = project / ".claude/skills/hack-skill"
        check(hud.assign_set("hack", proj))
        assert claude_link.is_symlink()
        check(hud.assign_set("", proj))
        assert dst.is_symlink(), "preserve a preexisting user link to the same source"
        assert not claude_link.is_symlink(), "remove the Task Group's own link"
        dst.unlink()

        # Existing skills-only groups retain their cleanup behavior when changing Task Groups.
        legacy = project / hud.GROUP_SKILL_SOURCE / "old-skill"
        legacy.mkdir()
        (legacy / "SKILL.md").write_text("---\nname: old-skill\ndescription: legacy test\n---\n")
        check(hud.modify_group("add", "ordinary", "old-skill", "skill", str(legacy)))
        legacy_dst = project_links / "old-skill"
        check(hud.assign_set("ordinary", proj))
        assert legacy_dst.is_symlink()
        check(hud.assign_set("hack", proj))
        assert not legacy_dst.is_symlink() and dst.is_symlink()
        check(hud.assign_set("ordinary", proj))
        assert legacy_dst.is_symlink() and not dst.is_symlink()
        check(hud.assign_set("", proj))
        assert not legacy_dst.is_symlink() and not dst.is_symlink()

        # A record from a version without an ownership ledger (before 0.7.0) owns no link: nothing is deleted on its authority.
        check(hud.assign_set("ordinary", proj))
        restore_file = Path(hud.SETS_FILE + ".restore")
        older = json.loads(restore_file.read_text())
        older[proj].pop("links")
        restore_file.write_text(json.dumps(older))
        dst.symlink_to(source)
        check(hud.assign_set("hack", proj))
        assert legacy_dst.is_symlink() and dst.is_symlink(), "links without a ledger entry are never deleted"
        check(hud.assign_set("", proj))
        assert legacy_dst.is_symlink() and dst.is_symlink()
        dst.unlink()
        legacy_dst.unlink()

        # If state cannot be recorded, files and the previous assignment both stay as before.
        check(hud.assign_set("ordinary", proj))
        write_json = hud.write_json
        for broken in (hud.SETS_FILE + ".restore", hud.SETS_FILE):
            def fail_record(path, *args, **kwargs):
                if path == broken:
                    raise OSError("injected metadata write failure")
                write_json(path, *args, **kwargs)

            hud.write_json = fail_record
            try:
                ok, err = hud.assign_set("hack", proj)
            finally:
                hud.write_json = write_json
            assert not ok and "injected metadata write failure" in err, err
            assert not agents.exists() and not dst.is_symlink() and legacy_dst.is_symlink()
            assert hud._mcp_get_active_task_group(proj)["task_group"] == "ordinary"

        try:
            hud._mcp_get_active_task_group(str(root))
        except ValueError:
            pass
        else:
            raise AssertionError("accepted an unregistered project")

        # Independent CLI processes share a lock and fully apply one group after the other.
        check(hud.modify_group("instructions", "second", "Second task instruction"))
        Path(hud.MANAGED_SETTINGS).write_text("{}")
        env = dict(os.environ, HOME=hud.HOME, CODEX_HOME=str(root / "codex-home"), AGENT_HUD_HOME=str(data))
        env.pop("CLAUDE_HUD_DISABLE", None)

        def apply(name):
            return subprocess.run([sys.executable, str(ROOT / "server.py"), "apply", name, proj],
                                  capture_output=True, text=True, env=env, timeout=20)

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            for run in pool.map(apply, ("hack", "second")):
                assert run.returncode == 0, (run.stdout, run.stderr)
        status = hud._mcp_get_active_task_group(proj)
        body = agents.read_text()
        assert status["instructions"] == "applied" and body.count(hud.GROUP_INSTRUCTION_START) == 1
        if status["task_group"] == "hack":
            assert "Hack task instruction" in body and dst.is_symlink()
        else:
            assert status["task_group"] == "second" and "Second task instruction" in body and not dst.is_symlink()
        check(hud.assign_set("", proj))
        assert not agents.exists() and not dst.is_symlink()

        print("PASS")


if __name__ == "__main__":
    main()
