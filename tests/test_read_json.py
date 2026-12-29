"""설정 파일이 JSON 객체가 아닐 때 대시보드 전체가 죽지 않는지 본다.
   read_json은 파싱 실패만 빈 값으로 바꾸고 있어서, 파일 내용이 [] 나 "x" 처럼 형식은 맞지만
   객체가 아니면 그대로 돌려줬고, 뒤따르는 .get()에서 /api/state 전체가 실패했다.
   python3 tests/test_read_json.py"""
import importlib.util, json, os, shutil, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("hud", os.path.join(ROOT, "server.py"))
hud = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hud)


def check_onboarding():
    # 지시서: 설치 단서는 해당 에이전트 전용이어야 하며 패널은 활동 DB에 접근하지 않는다.
    from unittest.mock import patch
    from hud_activity import cli
    from pathlib import Path
    with tempfile.TemporaryDirectory() as root, patch.object(hud, "HOME", root), \
         patch.object(hud.shutil, "which", return_value=None), \
         patch.object(cli, "Store", side_effect=AssertionError("store accessed")):
        home = Path(root)
        project = home / "project[1]"
        (project / ".claude").mkdir(parents=True)
        (project / ".agents").mkdir()
        (home / ".claude" / "tools" / "agent-hud").mkdir(parents=True)
        (home / ".gemini").mkdir()
        activity = {"registered": True, "enabled": [], "sessions": []}
        def state():
            return hud.onboarding_state(str(project), [str(project)], {"groups": []}, activity)
        assert state()["agents"] == [], "공유 폴더만으로 설치된 에이전트가 되면 안 된다"
        (home / ".claude" / "projects").mkdir()
        (home / ".codex" / "sessions").mkdir(parents=True)
        (home / ".gemini" / "antigravity-cli").mkdir()
        paths = {"claude": project / ".claude" / "settings.local.json", "codex": home / ".codex" / "hooks.json", "agy": project / ".agents" / "hooks.json"}
        for provider, path in paths.items():
            for launcher in (["agent-hud"], ["/Users/me/My Tools/bin/agent-hud"], ["python3", os.path.join(ROOT, "server.py")], ["env", "AGENT_HUD_HOME=/trial home", "python3", "/Users/me/My Tools/server.py"]):
                # 활동 명세의 실제 hook_plan 출력과 지시서의 각 에이전트 설치 단서.
                path.write_text(json.dumps(cli.hook_plan(provider, launcher)))
                agent = next(a for a in state()["agents"] if a["id"] == provider)
                assert agent["hook"] == "installed", (provider, launcher, agent)
            path.unlink()
        # S5: 사용자 전역 설정은 다른 도구의 항목과 함께 있어도 HUD 항목만 판정한다.
        agy_global = home / '.gemini' / 'config' / 'hooks.json'
        agy_global.parent.mkdir(parents=True)
        def agy_state(project_path=str(project), registered=None):
            result = hud.onboarding_state(project_path, [str(project)] if registered is None else registered,
                                          {'groups': []}, activity)
            return next(a for a in result['agents'] if a['id'] == 'agy')['hook']
        other_hooks = {'herdr': {'SessionStart': []}, 'orca-status': {'Stop': []}}
        agy_global.write_text(json.dumps({**other_hooks, **cli.hook_plan('agy', ['agent-hud'])}))
        assert agy_state('', []) == 'installed'
        agy_global.write_text(json.dumps(other_hooks))
        assert agy_state() == 'missing'
        agy_global.write_text('{broken')
        assert agy_state() == 'unknown'
        paths['agy'].write_text(json.dumps(cli.hook_plan('agy', ['agent-hud'])))
        assert agy_state() == 'installed'  # 한쪽을 읽지 못해도 다른 쪽에서 찾으면 설치됨
        agy_global.unlink()
        assert agy_state() == 'installed'
        paths['agy'].unlink()
        path = paths["claude"]
        def check(content, expected):
            path.write_text(content)
            agent = next(a for a in state()["agents"] if a["id"] == "claude")
            assert agent["hook"] == expected, (content, agent)
        check(json.dumps({"permissions": {"allow": ["Bash(agent-hud activity ingest claude Start)"]}}), "missing")
        check(json.dumps({**cli.hook_plan("claude", ["agent-hud"]), "disableAllHooks": True}), "missing")
        check("{broken", "unknown")
        check(json.dumps(cli.hook_plan("codex", ["agent-hud"])), "missing")
        check(json.dumps({"hooks": {"X": [{"command": "echo agent-hud activity ingest claude X"}]}}), "missing")
        path.unlink()
        backup = project / ".claude" / "settings.backup.json"
        backup.write_text(json.dumps(cli.hook_plan("claude", ["agent-hud"])))
        assert next(a for a in state()["agents"] if a["id"] == "claude")["hook"] == "missing"
        backup.unlink()
        # 지시서: 빈 그룹은 단계 완료가 아니고, 등록 전에도 훅 출력 명령을 볼 수 있다.
        empty = hud.onboarding_state(str(project), [], {"groups": [{"members": []}]}, {"registered": False})
        assert empty["group_count"] == 0 and "activity hooks claude" in empty["hook_commands"]["claude"]
        assert hud.onboarding_state(str(project), [], {"groups": [{"members": [{"mode": "always"}]}]}, {"registered": False})["group_count"] == 1
        path.write_text('{}')
        path.unlink()
        # 설정을 변경하지 않고 관측 켜짐과 세션 유무를 기존 응답으로 나눈다.
        paths['claude'].write_text(json.dumps(cli.hook_plan('claude', ['agent-hud'])))
        activity['enabled'] = ['claude']
        with patch.object(hud.os.path, 'isfile', return_value=False):
            agent = next(a for a in state()['agents'] if a['id'] == 'claude')
            assert agent['stage_requests'] == {'enabled': False, 'reason': 'command'}
        with patch.object(hud.shutil, 'which', side_effect=lambda name: '/bin/agent-hud' if name == 'agent-hud' else None):
            agent = next(a for a in state()['agents'] if a['id'] == 'claude')
            assert agent['stage_requests'] == {'enabled': True, 'reason': None}
            activity['enabled'] = []
            assert next(a for a in state()['agents'] if a['id'] == 'claude')['stage_requests']['reason'] == 'activity'
        local_command = home / '.local/bin/agent-hud'
        local_command.parent.mkdir(parents=True)
        local_command.write_text('#!/bin/sh\n')
        local_command.chmod(0o755)
        activity['enabled'] = ['claude']
        assert next(a for a in state()['agents'] if a['id'] == 'claude')['stage_requests']['enabled']
        paths['claude'].unlink()
        assert next(a for a in state()['agents'] if a['id'] == 'claude')['stage_requests']['reason'] == 'connection'
        activity.update(enabled=["claude"], sessions=[{"provider": "claude"}])
        result = state()
        assert result["sessions"] and next(a for a in result["agents"] if a["id"] == "claude")["enabled"]


def check_request_memo():
    # 한 요청 안에서는 재사용하고, 수정·예외 뒤에는 오래된 값을 남기지 않는다.
    from unittest.mock import patch
    hud._request_memo.cache = {}
    try:
        with patch.object(hud, '_read_json', return_value={'/one': 1}) as read, \
             patch.object(hud.os.path, 'isdir', return_value=True):
            assert hud.known_projects() == ['/one']
            assert hud.known_projects() == ['/one']
            assert read.call_count == 1
            hud._invalidate_request({'known_projects'})
            hud.known_projects()
            assert read.call_count == 2
    finally:
        hud._request_memo.cache = None
    with patch.object(hud, '_build_state', side_effect=RuntimeError('fixture')):
        try:
            hud.build_state()
        except RuntimeError:
            pass
        else:
            assert False, '예외를 삼키면 안 된다'
    assert hud._request_memo.cache is None
    with tempfile.TemporaryDirectory() as root, patch.object(hud, 'PROJECTS_FILE', os.path.join(root, 'projects.json')):
        a, b = os.path.join(root, 'a'), os.path.join(root, 'b')
        os.mkdir(a); os.mkdir(b)
        hud.write_json(hud.PROJECTS_FILE, {a: 1})
        hud._request_memo.cache = {}
        try:
            assert hud.known_projects() == [a]
            hud.write_json(hud.PROJECTS_FILE, {b: 2})
            assert hud.known_projects() == [b]
        finally:
            hud._request_memo.cache = None

    # 설치 목록과 마켓 목록을 같은 요청에서 바꿔도 새로운 스킬 경로를 본다.
    with tempfile.TemporaryDirectory() as root, patch.object(hud, 'CLAUDE_DIR', os.path.join(root, 'claude')):
        from pathlib import Path
        plugins = Path(hud.CLAUDE_DIR) / 'plugins'; plugins.mkdir(parents=True)
        installed = plugins / 'installed_plugins.json'; markets = plugins / 'known_marketplaces.json'
        plugin = Path(root) / 'plugin'; plugin.mkdir()
        extra = plugin / 'extra'; extra.mkdir(); (extra / 'SKILL.md').write_text('fixture')
        market = Path(root) / 'market' / '.claude-plugin'; market.mkdir(parents=True)
        hud.write_json(str(installed), {'plugins': {}})
        hud.write_json(str(markets), {})
        hud._request_memo.cache = {}
        try:
            assert hud._loaded_plugin_skills() == {}
            hud.write_json(str(installed), {'plugins': {'p@m': [{'installPath': str(plugin)}]}})
            assert hud._loaded_plugin_skills() == {'p@m': {}}
            hud.write_json(str(market / 'marketplace.json'), {'plugins': [{'name': 'p', 'skills': 'extra'}]})
            hud.write_json(str(markets), {'m': {'installLocation': str(market.parent)}})
            assert hud._loaded_plugin_skills()['p@m']['extra'] == str(extra)
            assert hud.local_path(str(extra)) in hud._plugin_skill_paths()
            hud.write_json(str(markets), {})
            assert hud._loaded_plugin_skills()['p@m'] == {}
            assert hud._plugin_skill_paths() == set()
            hud.write_json(str(markets), {'m': {'installLocation': str(market.parent)}})
            assert hud.local_path(str(extra)) in hud._plugin_skill_paths()
            hud.write_json(str(installed), {'plugins': {}})
            assert hud._plugin_skill_paths() == set()
        finally:
            hud._request_memo.cache = None

    # 활동과 워크트리 패널은 같은 스냅샷을 각자 독립적으로 가공한다.
    from hud_activity import cli
    sample = {'provider': 'claude', 'recent': [], 'observations': [], 'tool_times': []}
    calls = []
    def sessions(home, project):
        calls.append((home, project))
        return ['claude'], [sample]
    with patch.object(cli, '_sessions', sessions):
        hud._request_memo.cache = {}
        reader = hud._memoized(cli._sessions)
        try:
            panel = cli.read_panel('home', '/project', ['/project'], reader)
            board = cli.read_board('home', '/project', ['/project'], reader)
        finally:
            hud._request_memo.cache = None
        assert len(calls) == 1
        assert panel['sessions'][0]['provider'] == board['sessions'][0]['provider'] == 'claude'
        assert sample == {'provider': 'claude', 'recent': [], 'observations': [], 'tool_times': []}


def check_handler_errors():
    # 예외 원문은 로그에만 남고 GET과 POST에는 공통 500 응답을 보낸다.
    import io
    from contextlib import redirect_stderr
    from unittest.mock import patch
    h = object.__new__(hud.Handler)
    sent = []
    h._send_json = lambda obj, code=200: sent.append((obj, code))
    log = io.StringIO()
    with redirect_stderr(log), patch.object(hud, 'build_state', side_effect=RuntimeError('private detail')):
        h.path = '/api/state'; h.do_GET()
    assert sent.pop() == ({'ok': False, 'error': 'internal error'}, 500)
    assert 'private detail' in log.getvalue() and 'Traceback' in log.getvalue()
    payload = json.dumps({'project': '/fixture', 'name': 'x', 'enable': True}).encode()
    h.path = '/api/toggle'; h.headers = {'Content-Length': str(len(payload))}; h.rfile = io.BytesIO(payload)
    with redirect_stderr(log), patch.object(hud, 'known_projects', return_value=['/fixture']), \
         patch.object(hud, 'set_plugins', side_effect=RuntimeError('post detail')):
        h.do_POST()
    assert sent.pop() == ({'ok': False, 'error': 'internal error'}, 500)
    assert 'post detail' in log.getvalue()
    # 이미 응답을 시작했다면 두 번째 응답을 보내지 않는다.
    def started(project):
        h._response_started = True
        raise RuntimeError('after headers')
    with redirect_stderr(log), patch.object(hud, 'build_state', side_effect=started):
        h.path = '/api/state'; h.do_GET()
    assert not sent
    with redirect_stderr(log), patch.object(hud, 'build_state', side_effect=BrokenPipeError()):
        before = log.getvalue(); h.do_GET(); assert log.getvalue() == before
    # 먼저 손상 거절이 있었더라도 뒤따른 내부 오류는 HTTP 500을 유지한다.
    def fail_after_reject(*args):
        hud._request_memo.damaged_rejected = True
        raise RuntimeError('later failure')
    body = json.dumps({'project': '/fixture', 'name': 'x', 'enable': True}).encode()
    h = object.__new__(hud.Handler); captured = []
    h._send_body = lambda raw, kind, code=200: captured.append((json.loads(raw), code))
    h.path = '/api/toggle'; h.headers = {'Content-Length': str(len(body))}; h.rfile = io.BytesIO(body)
    with redirect_stderr(log), patch.object(hud, 'known_projects', return_value=['/fixture']), \
         patch.object(hud, 'set_plugins', side_effect=fail_after_reject): h.do_POST()
    assert captured == [({'ok': False, 'error': 'internal error'}, 500)]

    # 프로젝트 목록 저장 오류는 기존처럼 진행하되 진단할 수 있게 로그를 남긴다.
    for op, initial in ((hud.remember_project, {}), (hud.register_project, {}),
                        (hud.unregister_project, {'/fixture': 1})):
        log = io.StringIO()
        with redirect_stderr(log), patch.object(hud, 'read_json', return_value=initial), \
             patch.object(hud, 'write_json', side_effect=OSError('write failed')), \
             patch.object(hud.os.path, 'isdir', return_value=False):
            op('/fixture')
        assert 'could not save projects' in log.getvalue()

    # 백그라운드 적용 실패는 다음 대기까지 계속 진행하면서 원인 위치를 남긴다.
    log = io.StringIO()
    with redirect_stderr(log), patch.object(hud, 'auto_apply_worktrees_once', side_effect=ValueError('loop failed')), \
         patch.object(hud, '_worktree_wait_for_next_poll', side_effect=StopIteration):
        try:
            hud._worktree_apply_loop()
        except StopIteration:
            pass
    assert 'Traceback' in log.getvalue() and 'loop failed' in log.getvalue()


def check_damaged_files():
    # 깨진 등록 목록은 보관 사본 하나만 남기고 원본을 지키며, 고치면 다시 저장한다.
    import io
    from unittest.mock import patch
    from pathlib import Path
    with tempfile.TemporaryDirectory() as root, patch.object(hud, 'TOOL_DIR', root), \
         patch.object(hud, 'PROJECTS_FILE', os.path.join(root, 'projects.json')):
        project = Path(root) / 'project'; project.mkdir()
        path = Path(hud.PROJECTS_FILE); path.write_text('{broken')
        h = object.__new__(hud.Handler); sent = []
        h._send_body = lambda data, content_type, code=200: sent.append((json.loads(data), code))
        payload = json.dumps({'path': str(project)}).encode()
        def post():
            h.path = '/api/register'; h.headers = {'Content-Length': str(len(payload))}; h.rfile = io.BytesIO(payload)
            h.do_POST(); return sent[-1][0]
        assert post() == {'ok': False, 'error': 'data file damaged'}
        assert path.read_text() == '{broken'
        backups = list(Path(root).glob('projects.json.corrupt-*'))
        assert len(backups) == 1 and backups[0].read_text() == '{broken'
        assert post()['ok'] is False and len(list(Path(root).glob('projects.json.corrupt-*'))) == 1
        with hud._damaged_lock:
            hud._damaged_files.clear()  # 새 프로세스가 같은 손상을 다시 읽는 상황
        assert post()['ok'] is False and len(list(Path(root).glob('projects.json.corrupt-*'))) == 1
        with patch.object(hud, '_build_state', return_value={'panels': []}):
            state = hud.build_state()
        assert str(path) in state['damaged_files'] and state['damaged_backups'][str(path)] == str(backups[0])
        path.write_text('{}'); assert post()['ok'] and str(project) in json.loads(path.read_text())
        with patch.object(hud, '_build_state', return_value={'panels': []}):
            assert not hud.build_state()['damaged_files']
        path.write_text('[]'); assert not post()['ok'] and path.read_text() == '[]'
        path.unlink(); assert post()['ok']
        # 다른 HUD 데이터도 손상된 원본 위에 직접 쓰지 않는다.
        for name in ('modes.json', 'project-sets.json', 'project-sets.json.restore', 'worktree-skills.json', 'link-dirs.json'):
            damaged = Path(root) / name; damaged.write_text('[]')
            try: hud.write_json(str(damaged), {'new': True})
            except hud.DamagedDataError: pass
            else: assert False, name
            assert damaged.read_text() == '[]' and len(list(Path(root).glob(name + '.corrupt-*'))) == 1
        # 호출자가 명시한 실패 응답은 손상 플래그로 덮어쓰지 않는다.
        def rejected(*args):
            try: hud.write_json(str(Path(root) / 'modes.json'), {})
            except OSError: return False, 'other message'
        payload2 = json.dumps({'project': str(project), 'name': 'p', 'enable': True}).encode()
        h.path = '/api/toggle'; h.headers = {'Content-Length': str(len(payload2))}; h.rfile = io.BytesIO(payload2)
        with patch.object(hud, 'known_projects', return_value=[str(project)]), patch.object(hud, 'set_plugins', rejected):
            h.do_POST()
        assert sent[-1][0] == {'ok': False, 'error': 'other message'}
        unreadable = str(Path(root) / 'unreadable.json')
        real_open = open
        def deny(path, *args, **kwargs):
            if os.fspath(path) == unreadable:
                raise PermissionError('fixture')
            return real_open(path, *args, **kwargs)
        with patch('builtins.open', side_effect=deny):
            assert hud.read_json(unreadable) == {}
            assert hud._damaged_files[unreadable] is None
        # 교체가 실패해도 임시 파일은 남지 않는다.
        with patch.object(hud.os, 'replace', side_effect=OSError('fixture')):
            try: hud.write_json(str(path), {})
            except OSError: pass
            else: assert False
        assert not list(Path(root).glob('*.tmp'))


def check_damaged_start():
    # 시작 등록을 거절해도 서버 준비의 다음 단계에 도달한다.
    import io, sys
    from contextlib import redirect_stderr
    from unittest.mock import patch
    with patch.object(sys, 'argv', ['server.py']), patch.object(hud, 'hud_alive', return_value=False), \
         patch.object(hud, 'register_project', side_effect=hud.DamagedDataError()), \
         patch.object(hud, 'cleanup_known_projects', side_effect=StopIteration), redirect_stderr(io.StringIO()):
        try: hud.main()
        except StopIteration: pass
        else: assert False, '서버 준비에 도달하지 못했다'


def main():
    tmp = tempfile.mkdtemp()
    try:
        for bad in ([], "x", 3, None):
            p = os.path.join(tmp, "f.json")
            with open(p, "w") as f:
                json.dump(bad, f)
            assert hud.read_json(p) == {}, (bad, hud.read_json(p))
            assert hud.read_json(p, {"k": 1}) == {"k": 1}, bad

        proj = os.path.join(tmp, "proj")
        os.makedirs(os.path.join(proj, ".claude"))
        for name in ("settings.json", "settings.local.json"):
            with open(os.path.join(proj, ".claude", name), "w") as f:
                f.write("[]")
        state = hud.build_state(proj)                     # 여기서 AttributeError가 나던 자리
        assert len(state["panels"]) >= 3, state.keys()

    finally:
        shutil.rmtree(tmp)
    check_onboarding()
    check_request_memo()
    check_handler_errors()
    check_damaged_files()
    check_damaged_start()
    # parse_qs가 한 번 해석한 % 표기를 다시 풀면 다른 프로젝트를 선택한다.
    from unittest.mock import patch
    h = object.__new__(hud.Handler); h.path = "/api/state?project=%2FProject%2520A"
    captured = []
    h._send_json = captured.append
    with patch.object(hud, "build_state", side_effect=lambda p: {"project": p}):
        h.do_GET()
    assert captured == [{"project": "/Project%20A"}], captured
    print("ok")


if __name__ == "__main__":
    main()
