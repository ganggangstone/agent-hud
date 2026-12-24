"""Apply and clear Task Groups across the current checkouts of one temporary repository."""
import importlib.util
import json
import os
from pathlib import Path
import socketserver
import subprocess
import sys
import tempfile
import threading
import urllib.request

from test_worktrees import git, repo, skill

ROOT = Path(__file__).resolve().parents[1]


def main():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        home = root / "home"
        data = root / "hud"
        os.environ["HOME"] = str(home)
        os.environ["AGENT_HUD_HOME"] = str(data)
        os.environ["CODEX_HOME"] = str(home / ".codex")
        spec = importlib.util.spec_from_file_location("hud", ROOT / "server.py")
        hud = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hud)
        hud.HOME, hud.CLAUDE_DIR = str(home), str(home / ".claude")
        main_repo = repo(root / "main repo")
        checkout = root / "other checkout"
        git(main_repo, "worktree", "add", "-q", "--detach", str(checkout))
        unrelated = repo(root / "unrelated repo")
        sub = main_repo / "nested"
        sub.mkdir()
        source = skill(home / ".claude/skills/sample")
        hud.write_json(hud.PROJECTS_FILE, {str(main_repo): 1})
        hud.write_json(hud.MODES_FILE, {"Work": {"skills": ["sample"], "sources": {"sample": source},
                                                "instructions": "Repository task instructions."}})
        plugins = home / ".claude/plugins"
        plugins.mkdir()
        hud.write_json(str(plugins / "installed_plugins.json"), {"plugins": {"sample@m": []}})

        def request(payload):
            req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST")
            with urllib.request.urlopen(req, timeout=20) as response:
                return json.load(response)

        with socketserver.ThreadingTCPServer(("127.0.0.1", 0), hud.Handler) as server:
            url = f"http://127.0.0.1:{server.server_address[1]}/api/activate"
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            result = request({"project": str(main_repo), "group": "Work", "scope": "repo"})
            assert result["ok"], result
            assert set(result["results"]) == {str(main_repo), str(checkout)}
            identity = hud.git_repository(str(main_repo))
            assert hud.read_json(hud.SETS_FILE)[identity["common_dir"]] == "Work"
            assert str(checkout) not in hud.known_projects(), "batch must not require or change registration"
            for folder in (main_repo, checkout):
                assert (folder / ".agents/skills/sample").resolve() == Path(source)
                assert "Repository task instructions" in (folder / "AGENTS.md").read_text()
            assert (main_repo / hud.LOCAL_SETTINGS).read_bytes() == (checkout / hud.LOCAL_SETTINGS).read_bytes()
            assert not (unrelated / "AGENTS.md").exists()
            assert not hud.assign_set_repo("Work", str(sub))["ok"]

            # 카드의 그룹 이름을 같이 보내 해제하면, 다른 그룹을 쓰는 체크아웃은 건너뛴다
            modes = hud.read_json(hud.MODES_FILE)
            hud.write_json(hud.MODES_FILE, {**modes, "Other": {"skills": [], "plugins": []}})
            assert hud.assign_set("Other", str(checkout))[0]
            result = request({"project": str(main_repo), "group": "", "scope": "repo", "from_group": "Work"})
            assert result["ok"] and result["results"][str(checkout)] == {"ok": True, "error": "", "skipped": "Other"}, result
            assert not (main_repo / "AGENTS.md").exists() and hud.read_json(hud.SETS_FILE)[str(checkout)] == "Other"
            result = request({"project": str(main_repo), "group": "Work", "scope": "repo"})
            assert result["ok"], result

            future = root / "future checkout"
            git(main_repo, "worktree", "add", "-q", "--detach", str(future))
            assert not (future / "AGENTS.md").exists(), "new worktrees are not selected automatically"
            result = request({"project": str(main_repo), "group": "", "scope": "repo"})
            assert result["ok"], result
            assert identity["common_dir"] not in hud.read_json(hud.SETS_FILE)
            for folder in (main_repo, checkout, future):
                assert not (folder / "AGENTS.md").exists()
                assert not (folder / ".agents/skills/sample").is_symlink()

            moved = root / "checkout moved away"
            checkout.rename(moved)
            result = request({"project": str(main_repo), "group": "Work", "scope": "repo"})
            assert not result["ok"]
            assert not result["results"][str(checkout)]["ok"], result
            assert result["results"][str(main_repo)]["ok"] and result["results"][str(future)]["ok"], result
            assert not (moved / "AGENTS.md").exists() and not checkout.exists()
            moved.rename(checkout)
            server.shutdown()
            worker.join(timeout=10)

        env = dict(os.environ, HOME=str(home), CODEX_HOME=str(root / "codex-home"))
        env.pop("CLAUDE_HUD_DISABLE", None)
        run = subprocess.run([sys.executable, str(ROOT / "server.py"), "apply", "--off", "--repo", str(main_repo)],
                             env=env, capture_output=True, text=True, timeout=20)
        assert run.returncode == 0, run.stderr
        assert "3" in run.stdout
        assert not (main_repo / "AGENTS.md").exists() and not (future / "AGENTS.md").exists()
        print("PASS")


if __name__ == "__main__":
    main()
