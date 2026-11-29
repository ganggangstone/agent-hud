"""Exercise Task Group definition tools without modifying any registered project."""
import importlib.util
from pathlib import Path
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("hud", ROOT / "server.py")
hud = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(hud)


def raises_value_error(operation, *args, **kwargs):
    try:
        operation(*args, **kwargs)
    except ValueError:
        return
    raise AssertionError(f"{operation.__name__} accepted an invalid request")


def main():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        project = root / "project"
        project.mkdir()
        source = root / "original"
        source.mkdir()
        (source / "SKILL.md").write_text("---\nname: sample\ndescription: Test skill\n---\n")
        hud.HOME = str(root / "home")
        hud.CLAUDE_DIR = str(root / "home/.claude")
        hud.MANAGED_SETTINGS = str(root / "managed-settings.json")
        hud.LINK_DIRS_FILE = str(root / "link-dirs.json")
        hud._codex_config = lambda: {}
        hud._codex_global_instructions = lambda: []
        hud.MODES_FILE = str(root / "modes.json")
        hud.SETS_FILE = str(root / "project-sets.json")
        hud.PROJECTS_FILE = str(root / "projects.json")
        hud.skill_sources = lambda _: {"sample": str(source)}
        hud.skill_candidates = lambda: {"sample": [str(source)]}
        hud.known_plugin_names = lambda: {"plugin@market"}
        hud.plugin_skills = lambda: {}
        hud.write_json(hud.PROJECTS_FILE, {str(project): 1})

        raises_value_error(hud._mcp_edit_task_group, "missing", "instructions", instructions="Unexpected")
        raises_value_error(hud._mcp_create_task_group, "", "not saved")
        raises_value_error(hud._mcp_create_task_group, "invalid", hud.GROUP_INSTRUCTION_START)
        assert not Path(hud.MODES_FILE).exists()

        new = hud._mcp_create_task_group(" Draft ")
        assert new == {"name": "Draft", "plugins": [], "skills": []}
        before_duplicate = Path(hud.MODES_FILE).read_bytes()
        raises_value_error(hud._mcp_create_task_group, "Draft", "do not overwrite")
        assert Path(hud.MODES_FILE).read_bytes() == before_duplicate
        assert hud._mcp_get_task_group("Draft") == new

        added = hud._mcp_edit_task_group("Draft", "add", member="sample", kind="skill", source=str(source))
        assert added["skills"] == ["sample"] and added["sources"] == {"sample": str(source)}
        assert hud._mcp_edit_task_group("Draft", "manual", member="sample")["manual"] == ["sample"]
        assert "manual" not in hud._mcp_edit_task_group("Draft", "always", member="sample")
        assert "manual" in hud._mcp_edit_task_group("Draft", "manual", member="sample")
        assert hud._mcp_edit_task_group("Draft", "remove", member="sample", kind="skill") == new
        assert hud._mcp_get_task_group("Draft") == new, "last removal must keep the definition"

        assert hud._mcp_edit_task_group("Draft", "add", member="plugin@market", kind="plugin")["plugins"] == ["plugin@market"]
        hud.known_plugin_names = lambda: set()
        assert hud._mcp_edit_task_group("Draft", "remove", member="plugin@market", kind="plugin") == new

        assert hud._mcp_edit_task_group("Draft", "instructions", instructions="New instructions")["instructions"] == "New instructions"
        assert hud._mcp_edit_task_group("Draft", "instructions", instructions="") == new
        assert hud._mcp_create_task_group("Other", "Ready")["instructions"] == "Ready"
        before_invalid = Path(hud.MODES_FILE).read_bytes()
        raises_value_error(hud._mcp_edit_task_group, "Draft", "add", member="sample", kind="skill", source="/wrong/source")
        raises_value_error(hud._mcp_edit_task_group, "Draft", "add", member="sample")
        raises_value_error(hud._mcp_edit_task_group, "Draft", "add", member="plugin@market", kind="plugin")
        raises_value_error(hud._mcp_edit_task_group, "Draft", "instructions")
        raises_value_error(hud._mcp_edit_task_group, "Draft", "delete")
        raises_value_error(hud._mcp_get_task_group, "missing")
        assert Path(hud.MODES_FILE).read_bytes() == before_invalid

        assert [g["name"] for g in hud._mcp_list_task_groups()["task_groups"]] == ["Draft", "Other"]
        assert not Path(hud.SETS_FILE).exists() and not list(project.iterdir())
        assert hud._mcp_get_active_task_group(str(project))["task_group"] is None

        assert hud._mcp_set_active_task_group(str(project), "Other")["ok"]
        instruction_file = project / "AGENTS.md"
        applied = instruction_file.read_bytes()
        assert b"Ready" in applied
        hud._mcp_edit_task_group("Other", "instructions", instructions="Apply this next")
        assert instruction_file.read_bytes() == applied
        assert hud._mcp_get_active_task_group(str(project))["instructions"] == "pending"
        assert hud._mcp_set_active_task_group(str(project), "Other")["ok"]
        assert b"Apply this next" in instruction_file.read_bytes()
        print("PASS")


if __name__ == "__main__":
    main()
