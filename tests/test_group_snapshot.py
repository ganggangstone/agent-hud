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
            "skillOverrides": {"review-declared": "user-invocable-only", "omit": "off"},
        }))
        before = a_local.read_bytes()
        assert hud.snapshot_group("Snapshot", str(a))[0]
        expected = {"plugins": ["a@m"], "skills": ["keep", "review"], "manual": ["review"],
                    "sources": {"keep": str(home / ".claude/skills/keep"), "review": str(actual)}}
        assert hud.read_sets()["Snapshot"] == expected, hud.read_sets()
        assert a_local.read_bytes() == before
        assert not hud.snapshot_group("Snapshot", str(b))[0]
        assert hud.read_sets()["Snapshot"] == expected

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
        print("PASS")


if __name__ == "__main__":
    main()
