"""실제 임시 Git 저장소와 worktree에서 조회·추가·자동 적용을 검사한다."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import socketserver
import urllib.request
import sys
from contextlib import nullcontext
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def git(path, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    return subprocess.check_output(['git', '-C', str(path), *args], env=env, stderr=subprocess.STDOUT).decode().strip()


def repo(path):
    path.mkdir()
    git(path, 'init', '-q')
    git(path, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
        'commit', '--allow-empty', '-qm', 'fixture')
    return path


def skill(path):
    path.mkdir(parents=True)
    (path / 'SKILL.md').write_text('---\nname: sample\ndescription: fixture\n---\n')
    return str(path)


def main():
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        os.environ['HOME'] = str(base / 'fake-home')
        os.environ['AGENT_HUD_HOME'] = str(base / 'hud')
        os.environ['CODEX_HOME'] = str(base / 'fake-home/.codex')
        spec = importlib.util.spec_from_file_location('hud', ROOT / 'server.py')
        hud = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hud)
        original_known_projects, original_skill_sources = hud.known_projects, hud.skill_sources
        main_repo = repo(base / 'main repo')
        wt = base / 'linked\nworktree'
        git(main_repo, 'worktree', 'add', '-q', '--detach', str(wt))
        other = repo(base / 'other')
        nested = repo(main_repo / 'nested')
        sub = main_repo / 'packages'; sub.mkdir()
        src = skill(base / 'sources' / 'sample')
        config = {'skills': [{'name': 'sample', 'source': src}], 'dirs': list(hud.GROUP_LINK_DIRS)}
        hud.skill_sources = lambda project: {'sample': src}
        hud.known_projects = lambda: [str(main_repo), str(wt)]

        # 기록이 손상되면 링크를 만들기 전에 전체 적용을 거절한다.
        Path(hud.WORKTREE_FILE).write_text('{broken')
        failed = hud.apply_worktree_skills(str(main_repo), [str(wt)], config)
        assert not failed['ok'] and not (wt / '.agents/skills/sample').exists()
        Path(hud.WORKTREE_FILE).unlink()

        # Existing status predicate must reject dead and wrong links.
        for rel in hud.GROUP_LINK_DIRS:
            p = wt / rel / 'sample'; p.parent.mkdir(parents=True); p.symlink_to(base / 'missing')
        assert not hud.skill_is_shared(str(wt), 'sample', src), 'dead links were reported shared'
        for rel in hud.GROUP_LINK_DIRS:
            p = wt / rel / 'sample'; p.unlink(); p.symlink_to(skill(base / rel.replace('/', '-') / 'other-sample'))
        assert not hud.skill_is_shared(str(wt), 'sample', src), 'wrong sources were reported shared'
        for rel in hud.GROUP_LINK_DIRS:
            p = wt / rel / 'sample'
            before = os.readlink(p)
            ok, _ = hud.link_skill('sample', True, str(wt))
            assert not ok and os.readlink(p) == before, 'existing foreign link was replaced'
            p.unlink()
        for rel in hud.GROUP_LINK_DIRS:
            p = wt / rel / 'sample'
            if p.is_symlink(): p.unlink()

        # Existence alone does not mean the HUD process can read the skill.
        for rel in hud.GROUP_LINK_DIRS:
            (wt / rel / 'sample').symlink_to(src)
        assert hud.skill_is_shared(str(wt), 'sample', src)
        md = Path(src) / 'SKILL.md'
        mode = md.stat().st_mode
        real_open = open
        def permission_denied(path, *args, **kwargs):
            if os.fspath(path) == str(md):
                raise PermissionError('unreadable fixture')
            return real_open(path, *args, **kwargs)
        md.chmod(0)
        try:
            # Root bypasses mode bits; simulate the same OS error in that case.
            with patch('builtins.open', permission_denied) if os.geteuid() == 0 else nullcontext():
                assert not hud.skill_is_shared(str(wt), 'sample', src), 'unreadable source was reported shared'
                assert not hud.preview_worktree_skills(str(main_repo), [str(wt)], config)['ok']
                assert not hud.apply_worktree_skills(str(main_repo), [str(wt)], config)['ok']
                assert hud._create_skill_link(str(main_repo), '.agents/skills', 'sample', src) == 'source_missing'
                assert not (main_repo / '.agents').exists(), 'unreadable source created target directories'
                assert all((wt / rel / 'sample').is_symlink() for rel in hud.GROUP_LINK_DIRS)
        finally:
            md.chmod(mode)
        assert hud.skill_is_shared(str(wt), 'sample', src), 'restored readable source was not shared'
        for rel in hud.GROUP_LINK_DIRS:
            (wt / rel / 'sample').unlink()

        deeper = sub / 'deeper'; deeper.mkdir()
        mapping = hud.project_repos([str(main_repo), str(wt), str(sub), str(deeper), str(nested)])
        assert mapping[str(main_repo)] == str(main_repo)
        assert mapping[str(wt)] == str(main_repo)
        assert mapping[str(sub)] == str(main_repo)
        assert mapping[str(deeper)] == str(main_repo)
        assert mapping[str(nested)] == str(main_repo)
        assert hud.project_repos([str(wt)])[str(wt)] == str(main_repo)
        plain = base / 'plain'; plain.mkdir(); plain_child = plain / 'child'; plain_child.mkdir(); grandchild = plain_child / 'grandchild'; grandchild.mkdir()
        assert hud.project_repos([str(grandchild), str(plain_child), str(plain)]) == {str(plain): str(plain), str(plain_child): str(plain), str(grandchild): str(plain)}
        from hud_activity import adapters
        hud._project_repos_cache['paths'] = None
        with patch.object(adapters, 'git_place', wraps=adapters.git_place) as lookup, \
             patch.object(hud.time, 'monotonic', side_effect=[100, 129, 131]):
            hud.project_repos([str(plain), str(plain_child)])
            hud.project_repos([str(plain), str(plain_child)])
            assert lookup.call_count == 2
            hud.project_repos([str(plain), str(plain_child)])
            assert lookup.call_count == 4
        identity = hud.git_repository(str(main_repo))
        # 손상된 HEAD는 메타데이터만으로 정상이라고 판단하지 않는다.
        gitdir = Path((wt / '.git').read_text().strip()[8:])
        head = gitdir / 'HEAD'; old_head = head.read_text()
        try:
            for bad_head in ('', 'ref: ', 'broken'):
                head.write_text(bad_head)
                with patch.object(hud, 'git_repository', return_value=None) as fallback:
                    assert hud._worktree_repository(str(wt)) is None
                    fallback.assert_called_once_with(str(wt))
        finally:
            head.write_text(old_head)
        assert identity['common_dir'] == hud.git_repository(str(wt))['common_dir']
        assert identity['common_dir'] != hud.git_repository(str(other))['common_dir']
        assert identity['common_dir'] != hud.git_repository(str(nested))['common_dir']
        rows = hud.git_worktrees(identity)
        assert {r['path'] for r in rows} == {str(main_repo), str(wt)}, rows
        assert next(r for r in rows if r['path'] == str(wt))['detached']
        assert hud.collect_worktrees(str(sub))['can_apply'] is False, 'subfolder config escaped to root'

        # 계획 이후 기존 링크가 사라져도 쓰기 전에 저장소를 다시 확인한다.
        raced_row = {'project': str(wt), 'dir': '.agents/skills', 'name': 'sample', 'source': src, 'state': 'linked'}
        with patch.object(hud, '_skill_path_state', return_value='missing'), \
             patch.object(hud, 'git_repository', return_value=None), \
             patch.object(hud, '_create_skill_link') as create:
            assert hud._fill_skill_link(raced_row, identity) == 'unavailable'
            create.assert_not_called()

        # 새 워크트리가 늘어나도 자동 적용의 Git 조회는 행 수에 비례한다.
        for total in (10, 40):
            auto_repo = repo(base / f'auto-perf-{total}')
            auto_config = {'skills': [{'name': 'sample', 'source': src}], 'dirs': ['.agents/skills']}
            with patch.object(hud, 'WORKTREE_FILE', str(base / f'auto-perf-{total}.json')):
                assert hud.set_worktree_policy(str(auto_repo), auto_config, True)['ok']
                targets = []
                for i in range(total):
                    target = base / f'auto-perf-{total}-wt-{i}'
                    git(auto_repo, 'worktree', 'add', '-q', '--detach', str(target))
                    targets.append(target)
                with patch.object(hud.subprocess, 'run', wraps=subprocess.run) as calls:
                    hud.auto_apply_worktrees_once()
                    print(f'auto worktrees {total}: {calls.call_count} git calls')
                    assert calls.call_count <= 3 * total + 10
                data = hud.read_json(hud.WORKTREE_FILE)
                policy = data['repos'][hud.git_repository(str(auto_repo))['common_dir']]
                assert all((p / '.agents/skills/sample').is_symlink() for p in targets)
                assert all(policy['results'][str(p)]['ok'] for p in targets)
                assert all(policy['results'][str(p)]['rows'][0] == {
                    'project': str(p), 'dir': '.agents/skills', 'name': 'sample',
                    'source': src, 'state': 'linked'} for p in targets)
                with patch.object(hud.subprocess, 'run', wraps=subprocess.run) as calls:
                    hud.auto_apply_worktrees_once()
                    assert calls.call_count <= 3, calls.call_count

        # 임시 저장소의 행 수가 늘어도 조회에 쓰는 Git 호출은 세 번 이하다.
        perf_repo = repo(base / 'performance')
        perf_paths = []
        for count in (0, 10, 40):
            while len(perf_paths) < count:
                p = base / ('perf-wt-' + str(len(perf_paths)))
                git(perf_repo, 'worktree', 'add', '-q', '--detach', str(p))
                perf_paths.append(p)
            with patch.object(hud.subprocess, 'run', wraps=subprocess.run) as calls:
                hud.collect_worktrees(str(perf_repo))
                assert calls.call_count <= 3, (count, calls.call_count)
        for p in [perf_repo, *perf_paths, other, sub]:
            assert hud._worktree_repository(str(p)) == hud.git_repository(str(p)), str(p)
        # 90개 등록 경로와 40개 워크트리에서 요청 범위 메모의 효과를 비교한다.
        nested_project = perf_repo / 'nested-project'
        nested_project.mkdir()
        extra = [str(nested_project)]
        for i in range(88):
            folder = base / f'registered-{i}'
            folder.mkdir()
            extra.append(str(folder))
        hud.write_json(hud.PROJECTS_FILE, {p: 1000 - i for i, p in enumerate([str(perf_repo), *extra])})
        from hud_activity import cli
        db_reads = []
        def sessions(home, project):
            db_reads.append(project)
            return [], []
        skill_checks = []
        real_isdir = os.path.isdir
        def count_isdir(path):
            if str(path).endswith(('/.claude/skills', '/.agents/skills', '/.agent-hud/skills')):
                skill_checks.append(path)
            return real_isdir(path)
        known_calls, plugin_calls = [], []
        def count_known(frame, event, arg):
            if event == 'call' and frame.f_code is original_known_projects.__wrapped__.__code__:
                known_calls.append(1)
            plugin = getattr(hud._loaded_plugin_skills, '__wrapped__', hud._loaded_plugin_skills)
            if event == 'call' and frame.f_code is plugin.__code__:
                plugin_calls.append(1)
        with patch.object(hud, 'known_projects', original_known_projects), \
             patch.object(hud, 'skill_sources', original_skill_sources), \
             patch.object(cli, '_sessions', sessions):
            with patch.object(hud.os.path, 'isdir', side_effect=count_isdir) as dirs:
                baseline = hud._build_state(str(perf_repo))
                before = dirs.call_count
                skill_before = len(skill_checks)
            db_reads.clear()
            skill_checks.clear()
            with patch.object(hud.os.path, 'isdir', side_effect=count_isdir) as dirs, \
                 patch.object(hud.os, 'listdir', wraps=os.listdir) as lists, \
                 patch.object(hud.subprocess, 'run', wraps=subprocess.run) as runs, \
                 patch('builtins.open', wraps=open) as opens:
                sys.setprofile(count_known)
                try:
                    after_state = hud.build_state(str(perf_repo))
                finally:
                    sys.setprofile(None)
                assert dirs.call_count * 2 <= before, (before, dirs.call_count)
                assert len(skill_checks) * 2 <= skill_before, (skill_before, len(skill_checks))
                assert lists.call_count and runs.call_count and opens.call_count
            assert len(known_calls) == 1
            assert len(plugin_calls) == 1, len(plugin_calls)
            assert len(db_reads) == 1
            for state in (baseline, after_state):
                state.pop('ts'); state.pop('proc')
                state.pop('damaged_files', None); state.pop('damaged_backups', None)
            assert baseline == after_state
        moved = base / 'moved-worktree'
        git(perf_repo, 'worktree', 'move', str(perf_paths[0]), str(moved))
        assert hud._worktree_repository(str(moved)) == hud.git_repository(str(moved))
        missing = base / 'missing-worktree'
        git(perf_repo, 'worktree', 'add', '-q', '--detach', str(missing))
        import shutil
        shutil.rmtree(missing)
        assert hud._worktree_repository(str(missing)) == hud.git_repository(str(missing)) is None
        perf_identity = hud.git_repository(str(perf_repo))
        removed_row = next(r for r in hud.git_worktrees(perf_identity) if r['path'] == str(missing))
        assert removed_row.get('prunable') and not removed_row['available']

        preview = hud.preview_worktree_skills(str(main_repo), [str(wt)], config)
        assert preview['ok'] and all(r['state'] == 'missing' for r in preview['rows']), preview
        # A change after preview is preserved during execution.
        actual = wt / '.agents/skills/sample'; actual.mkdir(); (actual / 'SKILL.md').write_text('user')
        result = hud.apply_worktree_skills(str(main_repo), [str(wt)], config)
        assert (actual / 'SKILL.md').read_text() == 'user'
        assert any(r['state'] == 'occupied' for r in result['rows'])
        assert (wt / '.claude/skills/sample').is_symlink()
        assert not (wt / '.claude/settings.local.json').exists()
        second = hud.apply_worktree_skills(str(main_repo), [str(wt)], config)
        assert not any(r['state'] == 'created' for r in second['rows'])
        assert not hud.preview_worktree_skills(str(main_repo), [str(other)], config)['ok']
        assert not hud.preview_worktree_skills(str(main_repo), [str(nested)], config)['ok']
        assert not hud.preview_worktree_skills(str(sub), [str(wt)], config)['ok']
        assert not hud.preview_worktree_skills(str(main_repo), [str(wt)],
            {'skills': [{'name': '../escape', 'source': src}], 'dirs': hud.GROUP_LINK_DIRS})['ok']
        assert not hud.preview_worktree_skills(str(main_repo), [str(wt)],
            {'skills': [{'name': 'sample', 'source': src}], 'dirs': ['../escape']})['ok']
        assert not hud.preview_worktree_skills(str(main_repo), [str(wt)],
            {'skills': [{'name': 'sample', 'source': str(base / 'unknown')}], 'dirs': hud.GROUP_LINK_DIRS})['ok']
        assert hud.local_path('/Volumes/unrequested/skills') is None
        nas = base / 'nas'; nas.symlink_to('/Volumes/unrequested')
        assert hud.local_path(str(nas / 'skills')) is None
        dead = base / 'removed'; git(main_repo, 'worktree', 'add', '-q', '--detach', str(dead))
        git(main_repo, 'worktree', 'remove', str(dead))
        assert not hud.apply_worktree_skills(str(main_repo), [str(dead)], config)['ok']
        assert not dead.exists()
        target = base / 'root-link'; git(main_repo, 'worktree', 'add', '-q', '--detach', str(target))
        outside = base / 'outside'; outside.mkdir()
        (target / '.agents').symlink_to(outside)
        only_agents = {**config, 'dirs': ['.agents/skills']}
        blocked = hud.apply_worktree_skills(str(main_repo), [str(target)], only_agents)
        assert any(r['state'] == 'blocked' for r in blocked['rows'])
        assert list(outside.iterdir()) == []
        racing = base / 'racing'; git(main_repo, 'worktree', 'add', '-q', '--detach', str(racing))
        open_real = hud.os.open
        def replace_parent(path, flags, *args, **kwargs):
            if path == str(racing) and not (racing / '.agents').exists():
                (racing / '.agents').symlink_to(outside)
            return open_real(path, flags, *args, **kwargs)
        hud.os.open = replace_parent
        try:
            raced = hud.apply_worktree_skills(str(main_repo), [str(racing)], only_agents)
            assert any(r['state'] == 'blocked' for r in raced['rows'])
            assert list(outside.iterdir()) == []
        finally:
            hud.os.open = open_real
        dead_src = base / 'sources/dead'; dead_src.symlink_to(base / 'missing')
        hud.skill_sources = lambda project: {'sample': src, 'dead': str(dead_src)}
        missing_src_config = {'skills': [{'name': 'dead', 'source': str(dead_src)}], 'dirs': config['dirs']}
        assert not hud.preview_worktree_skills(str(main_repo), [str(wt)], missing_src_config)['ok']

        # Real HTTP requests validate source/target identity and return per-entry results.
        with socketserver.ThreadingTCPServer(('127.0.0.1', 0), hud.Handler) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True); worker.start()
            url = 'http://127.0.0.1:' + str(server.server_address[1]) + '/api/worktrees'
            def request(payload):
                req = urllib.request.Request(url, data=json.dumps(payload).encode(), method='POST')
                with urllib.request.urlopen(req) as response:
                    return json.load(response)
            p = {'project': str(main_repo), 'action': 'preview', 'targets': [str(wt)], 'config': config}
            assert request(p)['ok']
            assert request({'project': str(main_repo), 'action': 'group_auto', 'enabled': True}) == {'ok': False, 'error': 'no group assigned'}
            assert not request({**p, 'targets': [str(other)]})['ok']
            assert not request({**p, 'project': str(sub)})['ok']
            assert not request({**p, 'action': 'apply', 'targets': [str(dead)]})['ok']
            assert not dead.exists()
            server.shutdown(); worker.join()

        # Automatic application is opt-in; enabling it does not alter existing checkouts.
        assert hud.set_worktree_policy(str(main_repo), config, True)['ok']
        hud.auto_apply_worktrees_once()
        assert not (main_repo / '.agents').exists()
        new = base / 'new'; git(main_repo, 'worktree', 'add', '-q', '--detach', str(new))
        hud.auto_apply_worktrees_once()
        assert (new / '.agents/skills/sample/SKILL.md').is_file()
        ledger = hud.read_json(hud.WORKTREE_FILE)
        assert str(new / '.agents/skills/sample') in ledger['links']
        assert str(wt / '.agents/skills/sample') not in ledger['links'], 'user directory claimed'
        assert not hud.read_json(hud.SETS_FILE), 'skill sharing changed group assignment'
        hud.auto_apply_worktrees_once()
        assert (new / '.agents/skills/sample').is_symlink()
        # Foreign replacement stays intact on subsequent automatic polls.
        (new / '.agents/skills/sample').unlink(); (new / '.agents/skills/sample').symlink_to(base / 'missing')
        hud.auto_apply_worktrees_once()
        assert os.readlink(new / '.agents/skills/sample') == str(base / 'missing')
        assert hud.set_worktree_override(str(main_repo), str(new), 'exclude')['ok']
        (new / '.claude/skills/sample').unlink()
        hud.auto_apply_worktrees_once()
        assert not (new / '.claude/skills/sample').exists()
        assert hud.set_worktree_override(str(main_repo), str(new), 'custom', only_agents)['ok']
        hud.auto_apply_worktrees_once()
        assert not (new / '.claude/skills/sample').exists()
        other_src = skill(base / 'sources/other')
        hud.skill_sources = lambda project: {'sample': src, 'other': other_src}
        custom = {'skills': [{'name': 'other', 'source': other_src}], 'dirs': ['.agents/skills']}
        assert hud.set_worktree_override(str(main_repo), str(new), 'custom', custom)['ok']
        hud.auto_apply_worktrees_once()
        assert (new / '.agents/skills/other/SKILL.md').is_file()
        assert not (new / '.claude/skills/other').exists()
        assert (new / '.agents/skills/sample').is_symlink(), 'custom config deleted extra skill'
        assert not hud.set_worktree_override(str(main_repo), str(other), 'exclude')['ok']
        # The setup command applies the pinned custom config even without a server.
        env = dict(os.environ, AGENT_HUD_HOME=hud.TOOL_DIR, HOME=str(base / 'fake-home'))
        command = [sys.executable, str(ROOT / 'server.py'), 'worktrees']
        listed = subprocess.run(command + [str(main_repo)], env=env, capture_output=True, text=True)
        assert listed.returncode == 0 and str(new) in listed.stdout, listed.stderr
        (new / '.agents/skills/other').unlink()
        applied = subprocess.run(command + ['apply', str(new)], env=env, capture_output=True, text=True)
        assert applied.returncode == 0, applied.stderr + applied.stdout
        assert (new / '.agents/skills/other').is_symlink()
        assert hud.set_worktree_override(str(main_repo), str(new), 'exclude')['ok']
        excluded = subprocess.run(command + ['apply', str(new)], env=env, capture_output=True, text=True)
        assert excluded.returncode != 0
        assert hud.set_worktree_policy(str(main_repo), config, False)['ok']
        later = base / 'later'; git(main_repo, 'worktree', 'add', '-q', '--detach', str(later))
        hud.auto_apply_worktrees_once()
        assert not (later / '.agents').exists()
        assert not (new / '.claude/settings.local.json').exists()
        state = hud.collect_worktrees(str(main_repo))
        assert str(later) in {r['path'] for r in state['rows']}
        assert state['enabled'] is False
        # A deleted checkout remains informational only, including on the next poll.
        git(main_repo, 'worktree', 'remove', '--force', str(new))
        hud.auto_apply_worktrees_once()
        assert not new.exists()
        # Group auto policy: no existing checkout is changed; new checkouts wait for index.
        group_repo = repo(base / 'group-repo')
        (group_repo / 'tracked').write_text('fixture')
        git(group_repo, 'add', 'tracked')
        git(group_repo, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-qm', 'tracked')
        common = hud.git_repository(str(group_repo))['common_dir']
        hud.HOME, hud.CLAUDE_DIR = str(base / 'fake-home'), str(base / 'fake-home/.claude')
        hud.write_json(hud.MODES_FILE, {'Work': {'skills': ['sample'], 'sources': {'sample': src}}})
        assert hud.set_worktree_group_auto(str(group_repo), True) == {'ok': False, 'error': 'no group assigned'}
        hud.write_json(hud.SETS_FILE, {common: 'Work'})
        existing = base / 'group-existing'; git(group_repo, 'worktree', 'add', '-q', '--detach', str(existing))
        assert hud.set_worktree_policy(str(group_repo), config, True)['ok']
        assert hud.set_worktree_group_auto(str(group_repo), True)['ok']
        hud.auto_apply_worktrees_once()
        assert str(existing) not in hud.read_json(hud.SETS_FILE)
        assert hud.collect_worktrees(str(group_repo))['group_auto'] is True
        future = base / 'group-future'; git(group_repo, 'worktree', 'add', '-q', '--detach', str(future))
        index = Path(git(future, 'rev-parse', '--absolute-git-dir')) / 'index'
        saved_index = index.with_name('index.saved'); index.rename(saved_index)
        assert hud.auto_apply_worktrees_once() is True
        assert str(future) not in hud.read_json(hud.WORKTREE_FILE)['repos'][common]['seen']
        saved_index.rename(index)
        with patch.object(hud, '_apply_worktree_skills', wraps=hud._apply_worktree_skills) as link_apply:
            assert hud.auto_apply_worktrees_once() is False
            assert link_apply.call_count == 0
        assert hud.read_json(hud.SETS_FILE)[str(future)] == 'Work'
        result = hud.read_json(hud.WORKTREE_FILE)['repos'][common]['results'][str(future)]
        assert result['kind'] == 'group' and result['ok'] and result['rows'] == [] and result['at']
        assert not (future / '.agents/skills.json').exists() and not (future / '.codex/config.toml').exists()
        assert hud.set_worktree_group_auto(str(group_repo), False)['ok']
        off = base / 'group-off'; git(group_repo, 'worktree', 'add', '-q', '--detach', str(off))
        hud.auto_apply_worktrees_once(); assert str(off) not in hud.read_json(hud.SETS_FILE)
        assert hud.set_worktree_group_auto(str(group_repo), True)['ok']
        raced = base / 'group-raced'; git(group_repo, 'worktree', 'add', '-q', '--detach', str(raced))
        original_assign = hud.assign_set
        def disable_during_apply(group, path):
            result = original_assign(group, path)
            assert hud.set_worktree_group_auto(str(group_repo), False)['ok']
            return result
        with patch.object(hud, 'assign_set', disable_during_apply):
            hud.auto_apply_worktrees_once()
        policy = hud.read_json(hud.WORKTREE_FILE)['repos'][common]
        assert str(raced) not in policy['seen'] and str(raced) not in policy['results']
        assert hud.set_worktree_group_auto(str(group_repo), True)['ok']
        failed = base / 'group-failed'; git(group_repo, 'worktree', 'add', '-q', '--detach', str(failed))
        with patch.object(hud, 'assign_set', return_value=(False, 'fixture failure')) as attempt:
            hud.auto_apply_worktrees_once(); hud.auto_apply_worktrees_once()
            assert attempt.call_count == 1
        result = hud.read_json(hud.WORKTREE_FILE)['repos'][common]['results'][str(failed)]
        assert result['kind'] == 'group' and not result['ok'] and result['error'] == 'fixture failure'
        changed = base / 'group-changed'; git(group_repo, 'worktree', 'add', '-q', '--detach', str(changed))
        def change_group(group, path):
            hud.write_json(hud.SETS_FILE, {common: 'Other'})
            return True, ''
        with patch.object(hud, 'assign_set', change_group):
            hud.auto_apply_worktrees_once()
        policy = hud.read_json(hud.WORKTREE_FILE)['repos'][common]
        assert str(changed) not in policy['seen'] and str(changed) not in policy['results']
        # The actual poll prunes only repositories with group auto enabled.
        ledger = hud.read_json(hud.WORKTREE_FILE)
        ledger['repos'][common]['seen'] = [r['path'] for r in hud.git_worktrees(hud.git_repository(str(group_repo)))] + ['/missing-group', '/missing-with-result', '/missing-override']
        ledger['repos'][common].setdefault('results', {})['/missing-with-result'] = {'ok': True}
        ledger['repos'][common].setdefault('overrides', {})['/missing-override'] = {'mode': 'exclude'}
        disabled_common = hud.git_repository(str(main_repo))['common_dir']
        ledger['repos'][disabled_common]['seen'].append('/missing-skill-only')
        hud.write_json(hud.WORKTREE_FILE, ledger)
        with patch.object(hud.time, 'time', return_value=100): hud.auto_apply_worktrees_once()
        ledger = hud.read_json(hud.WORKTREE_FILE)
        assert ledger['repos'][common]['gone_at']['/missing-group'] == 100
        assert 'gone_at' not in ledger['repos'][disabled_common]
        with patch.object(hud.time, 'time', return_value=100 + 30 * 24 * 60 * 60): hud.auto_apply_worktrees_once()
        ledger = hud.read_json(hud.WORKTREE_FILE)
        assert '/missing-group' not in ledger['repos'][common]['seen']
        assert '/missing-with-result' not in ledger['repos'][common]['seen']
        assert '/missing-with-result' not in ledger['repos'][common]['results']
        assert '/missing-override' in ledger['repos'][common]['seen']
        assert '/missing-skill-only' in ledger['repos'][disabled_common]['seen']
        # Group history expires when missing unless an override protects it.
        month = 30 * 24 * 60 * 60
        history = {'seen': ['gone', 'returned', 'overridden', 'result'],
                   'overrides': {'overridden': {}}, 'results': {'result': {}}, 'gone_at': {'returned': 1}}
        hud._prune_group_seen(history, [{'path': 'returned'}], 100)
        assert history['gone_at'] == {'gone': 100, 'result': 100}
        hud._prune_group_seen(history, [{'path': 'returned'}], 100 + month - 1)
        assert 'gone' in history['seen']
        hud._prune_group_seen(history, [{'path': 'returned'}], 100 + month)
        assert history['seen'] == ['overridden', 'returned'] and 'gone_at' not in history
        assert 'result' not in history['results']
        history = {'seen': ['again']}
        hud._prune_group_seen(history, [], 100)
        hud._prune_group_seen(history, [{'path': 'again'}], 101)
        assert history['seen'] == ['again'] and 'gone_at' not in history

        # A checkout waiting for an index gets at most 60 seconds of fast polling.
        started = None
        for now in range(0, 60, 2):
            delay, started = hud._worktree_retry_interval(True, started, now)
            assert delay == 2 and started == 0
        assert hud._worktree_retry_interval(True, started, 60) == (15, 0)
        assert hud._worktree_retry_interval(True, started, 120) == (15, 0)
        assert hud._worktree_retry_interval(False, started, 121) == (15, None)
        assert hud._worktree_retry_interval(True, None, 122) == (2, 122)
        assert hud._worktree_retry_interval(True, 122, 181) == (1, 122)
        # Drive the real loop with an unfinished checkout and a fake monotonic clock.
        loop_clock = [0]; loop_delays = []
        def loop_wait(delay):
            loop_delays.append(delay); loop_clock[0] += delay
            if len(loop_delays) == 32: raise StopIteration
        with patch.object(hud, 'auto_apply_worktrees_once', return_value=True), \
             patch.object(hud.time, 'monotonic', side_effect=lambda: loop_clock[0]), \
             patch.object(hud, '_worktree_wait_for_next_poll', side_effect=loop_wait):
            try: hud._worktree_apply_loop()
            except StopIteration: pass
        assert loop_delays == [2] * 30 + [15, 15]
        # Simulated clock: idle repositories sleep 15s, active watchers poll every 2s.
        def wait_with_snapshots(snapshots):
            clock = [0]; sleeps = []; seq = iter(snapshots)
            def tick(seconds): sleeps.append(seconds); clock[0] += seconds
            with patch.object(hud, '_worktree_watch_snapshot', side_effect=lambda: next(seq)), \
                 patch.object(hud.time, 'monotonic', side_effect=lambda: clock[0]), \
                 patch.object(hud.time, 'sleep', side_effect=tick):
                hud._worktree_wait_for_next_poll()
            return sleeps
        assert wait_with_snapshots([{}, {}]) == [15]
        assert wait_with_snapshots([{'repo': 1}, {'repo': 2}]) == [2]
        assert wait_with_snapshots([{'repo': None}, {'repo': 3}]) == [2]
        assert wait_with_snapshots([{'repo': 1}] * 9) == [2, 2, 2, 2, 2, 2, 2, 1]
        print('PASS (real Git worktrees, preservation, manual and automatic application)')


if __name__ == '__main__':
    main()
