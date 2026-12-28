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
from unittest.mock import patch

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

        # 묶음 검증에서 한 항목이라도 틀리면 기존 파일을 건드리지 않는다.
        before = Path(hud.MODES_FILE).read_bytes()
        ok, _ = hud.add_group_members('Work', [{'kind': 'plugin', 'name': 'sample@m'},
                                               {'kind': 'skill', 'name': 'missing'}], 'manual', str(main_repo))
        assert not ok and Path(hud.MODES_FILE).read_bytes() == before
        ok, error = hud.add_group_members('Work', [{'kind': 'plugin', 'name': 'sample@m'}], 'manual', str(main_repo))
        assert ok, error
        assert hud.read_sets()['Work']['plugins'] == ['sample@m']
        assert 'sample@m' not in hud.read_sets()['Work'].get('manual', [])
        hud.write_json(hud.MODES_FILE, {'Work': {'skills': ['sample'], 'sources': {'sample': source},
                                                  'instructions': 'Repository task instructions.'}})
        recent = hud._recent_group_skills({'sessions': [
            {'provider': 'claude', 'observations': [{'kind': 'skill_invoked', 'subject': 'beta'},
                {'kind': 'skill_read', 'subject': 'alpha'}, {'kind': 'skill_invoked', 'subject': 'alpha'},
                {'kind': 'skill_invoked', 'subject': 'plugin:skill'}]},
            {'provider': 'agy', 'observations': [{'kind': 'skill_read', 'subject': 'ignored'}]}]})
        assert recent == ['alpha', 'beta']
        # 수동 모드가 통째로 켜지는 플러그인 안 스킬을 무시하지 않는다.
        hud.write_json(hud.MODES_FILE, {'Work': {'plugins': ['sample@m'], 'skills': []}})
        with patch.object(hud, '_loaded_plugin_skills', return_value={'sample@m': {'sample': source}}):
            before = Path(hud.MODES_FILE).read_bytes()
            ok, error = hud.add_group_members('Work', [{'kind': 'skill', 'name': 'sample'}], 'manual', str(main_repo))
            assert not ok and 'plugin skills' in error and Path(hud.MODES_FILE).read_bytes() == before
        Path(hud.MODES_FILE).write_text('{broken')
        ok, _ = hud.add_group_members('Work', [{'kind': 'plugin', 'name': 'sample@m'}], 'always', str(main_repo))
        assert not ok and Path(hud.MODES_FILE).read_text() == '{broken'
        Path(hud.MODES_FILE).unlink()
        hud.write_json(hud.MODES_FILE, {'Work': {'skills': ['sample'], 'sources': {'sample': source},
                                                  'instructions': 'Repository task instructions.'}})
        panel = hud.collect_groups({'project_dir': str(main_repo)})
        assert any(x['name'] == 'sample@m' and x['kind'] == 'plugin' for x in panel['add_candidates'])
        assert any(x['name'] == 'sample' and x['kind'] == 'skill' and 'Work' in x['groups'] for x in panel['add_candidates'])

        # 두 기록 중 배정 파일이 손상돼 있으면 복원 기록과 프로젝트를 바꾸지 않는다.
        restore_path = Path(hud.SETS_FILE + '.restore')
        restore_path.write_text('{}'); Path(hud.SETS_FILE).write_text('{broken')
        result = hud.assign_set('Work', str(main_repo))
        assert not result[0] and restore_path.read_text() == '{}'
        assert not (main_repo / '.agents/skills/sample').exists()
        identity = hud._checkout_identity(str(main_repo))
        old_path = str(root / 'removed-checkout')
        restore_path.write_text(json.dumps({old_path: identity}))
        original_restore = restore_path.read_bytes()
        with patch.object(hud, '_write_git_excludes') as write_excludes:
            try: hud._sync_worktree_records(str(main_repo))
            except OSError: pass
            assert restore_path.read_bytes() == original_restore
            write_excludes.assert_not_called()
        Path(hud.SETS_FILE).unlink(); restore_path.unlink()
        Path(hud.SETS_FILE).write_text('{}'); restore_path.write_text('{broken')
        result = hud.assign_set('Work', str(main_repo))
        assert not result[0] and Path(hud.SETS_FILE).read_text() == '{}'
        assert not (main_repo / '.agents/skills/sample').exists()
        Path(hud.SETS_FILE).unlink(); restore_path.unlink()

        # 그룹 저장 중에도 상태를 읽고, 다음 요청에서 미룬 정리를 다시 시도한다.
        locked, release, finished = threading.Event(), threading.Event(), threading.Event()
        errors = []
        def hold_group():
            with hud._group_transaction():
                locked.set()
                release.wait(10)
        def read_state():
            try:
                hud.build_state(str(main_repo))
            except Exception as e:
                errors.append(e)
            finally:
                finished.set()
        holder = threading.Thread(target=hold_group)
        holder.start(); assert locked.wait(5)
        with patch.object(hud, '_sync_worktree_records', wraps=hud._sync_worktree_records) as sync:
            reader = threading.Thread(target=read_state)
            reader.start()
            try:
                prompt = finished.wait(2)
            finally:
                release.set(); holder.join(5); reader.join(10)
            assert prompt, '상태 읽기가 그룹 잠금을 기다렸다'
            assert not errors, errors
            assert sync.call_count == 0
            hud.build_state(str(main_repo))
            assert sync.call_count == 1

        # 같은 스레드가 이미 잠금을 보유해도 두 번째 flock에서 기다리지 않는다.
        finished.clear(); errors.clear()
        def nested_read():
            with hud._group_transaction():
                read_state()
        nested = threading.Thread(target=nested_read, daemon=True)
        nested.start(); assert finished.wait(5), '같은 스레드에서 잠금 재진입이 멈췄다'
        nested.join(5); assert not errors, errors

        # 별도 프로세스가 파일 잠금을 잡은 경우에도 읽기는 기다리지 않는다.
        lock_code = "import fcntl,sys; f=open(sys.argv[1],'a'); fcntl.flock(f,fcntl.LOCK_EX); print('ready',flush=True); sys.stdin.readline()"
        other_lock = subprocess.Popen([sys.executable, '-c', lock_code, hud.SETS_FILE + '.lock'],
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            assert other_lock.stdout.readline().strip() == 'ready'
            finished.clear(); errors.clear()
            with patch.object(hud, '_sync_worktree_records', wraps=hud._sync_worktree_records) as sync:
                reader = threading.Thread(target=read_state, daemon=True); reader.start()
                prompt = finished.wait(2)
                other_lock.stdin.write('\n'); other_lock.stdin.flush(); reader.join(10)
                assert prompt and not errors, errors
                assert sync.call_count == 0
        finally:
            other_lock.stdin.close()
            other_lock.stdout.close()
            other_lock.wait(timeout=5)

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
