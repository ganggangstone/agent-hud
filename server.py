#!/usr/bin/env python3
"""Agent HUD: live status dashboard for a local Claude Code setup.

Extensibility: add a new panel by writing one function of shape
    def collect_x(ctx) -> dict   and appending it to PANELS.
Add a new plugin group by editing modes.json, or via the "+" button in the
dashboard UI itself — no code change needed either way.
"""
import json, os, re, shlex, urllib.request, http.server, socketserver, threading, webbrowser, sys, time, subprocess, shutil, resource, struct, zlib
from collections import deque
from contextlib import contextmanager, nullcontext
from typing import Literal
import copy, difflib, hashlib, stat, tempfile, inspect, traceback, glob, filecmp
import fcntl
from functools import wraps

_request_memo = threading.local()


def _memoized(fn):
    generator = inspect.isgeneratorfunction(fn)
    @wraps(fn)
    def run(*args, **kwargs):
        cache = getattr(_request_memo, 'cache', None)
        if cache is None:
            return fn(*args, **kwargs)
        key = (fn.__name__, args, tuple(sorted(kwargs.items())))
        if key not in cache:
            value = fn(*args, **kwargs)
            cache[key] = copy.deepcopy(list(value) if generator else value)
        value = copy.deepcopy(cache[key])
        return iter(value) if generator else value
    return run


def _invalidate_request(names):
    cache = getattr(_request_memo, 'cache', None)
    if cache is not None:
        for key in list(cache):
            if key[0] in names:
                del cache[key]

HOME = os.path.expanduser("~")
CLAUDE_DIR = os.path.join(HOME, ".claude")
# 기본값은 스크립트 옆이다 -- 저장소에서 바로 실행하거나 install.sh로 복사해 쓰는 경우.
# AGENT_HUD_HOME으로 옮길 수 있다. 패키지 매니저로 설치하면 코드가 업그레이드마다 통째로
# 갈리는 곳에 놓이므로, 사용자 데이터를 거기 두면 그룹과 프로젝트 목록이 날아간다.
TOOL_DIR = os.environ.get("AGENT_HUD_HOME") or os.path.dirname(os.path.abspath(__file__))
if __name__ == "__main__" and sys.argv[1:3] == ["activity", "ingest"]:
    from hud_activity.cli import ingest
    sys.exit(ingest(sys.argv[3:], TOOL_DIR))
if __name__ == "__main__" and sys.argv[1:3] == ["stage", "set"]:
    from hud_activity.cli import stage
    sys.exit(stage(sys.argv[2:]))
os.makedirs(TOOL_DIR, exist_ok=True)
PROJECTS_FILE = os.path.join(TOOL_DIR, "projects.json")
MODES_FILE = os.path.join(TOOL_DIR, "modes.json")
PROJECT_DIR = os.getcwd()  # fallback: cwd of whichever invocation started this process

VERSION = "0.9.2"
# 주소는 늘 같아야 한다. "앱으로 설치"한 Dock 아이콘과 북마크가 이 주소에 묶이므로, 포트가 밀리면
# 그것들이 다른 프로그램을 열게 된다. 개발 도구가 흔히 쓰는 번호(3000, 8000, 8080 등)와 겹치지 않고,
# macOS가 임시로 나눠 주는 범위(49152~)보다 아래인 번호를 쓴다.
PORT = int(os.environ.get("AGENT_HUD_PORT") or 41717)
UPDATE_REPO = "ganggangstone/agent-hud"
UPDATE_CACHE_FILE = os.path.join(TOOL_DIR, ".update_check.json")
UPDATE_CHECK_INTERVAL_SEC = 24 * 60 * 60


# 세션 훅과 화면 폴링이 동시에 목록을 고친다. 잠그지 않으면 한쪽이 읽는 사이 다른 쪽이 쓰다 만 파일을
# 읽고, 못 읽은 것을 빈 목록으로 알고 그 위에 써서 목록이 통째로 사라진다.
_projects_lock = threading.Lock()
_damaged_lock = threading.RLock()
_damaged_files = {}


class DamagedDataError(OSError):
    def __init__(self):
        super().__init__('data file damaged')


def _managed_data_path(path):
    path = os.path.abspath(os.fspath(path))
    root = os.path.abspath(TOOL_DIR)
    return os.path.commonpath((root, path)) == root and (path.endswith('.json') or path.endswith('.restore'))


def _damaged(path):
    if not _managed_data_path(path):
        return
    path = os.path.abspath(os.fspath(path))
    with _damaged_lock:
        if path in _damaged_files:
            return
        backup = None
        partial = None
        try:
            # 같은 손상을 다른 요청이나 재시작에서 발견해도 기존 사본을 재사용한다.
            filecmp.clear_cache()
            for existing in sorted(glob.glob(glob.escape(path) + '.corrupt-*')):
                if os.path.isfile(existing) and filecmp.cmp(path, existing, shallow=False):
                    backup = existing
                    break
            stamp = time.strftime('%Y%m%d-%H%M%S')
            base = path + '.corrupt-' + stamp
            for n in range(1000) if backup is None else ():
                candidate = base + (f'-{n}' if n else '')
                try:
                    with open(path, 'rb') as src, open(candidate, 'xb') as dst:
                        partial = candidate
                        shutil.copyfileobj(src, dst)
                    backup = candidate
                    partial = None
                    break
                except FileExistsError:
                    continue
        except OSError as e:
            if partial:
                try:
                    os.unlink(partial)
                except OSError:
                    pass
            print(f'agent-hud: could not preserve damaged file: {e}', file=sys.stderr)
        _damaged_files[path] = backup


def _data_file_valid(path):
    try:
        with open(path, encoding='utf-8') as f:
            valid = isinstance(json.load(f), dict)
    except FileNotFoundError:
        valid = not os.path.lexists(path)
    except (OSError, ValueError, UnicodeError, RecursionError):
        valid = False
    if not valid:
        _damaged(path)
    else:
        with _damaged_lock:
            _damaged_files.pop(os.path.abspath(os.fspath(path)), None)
    return valid


def _require_data_files(*paths):
    for path in paths:
        if not _data_file_valid(path):
            _request_memo.damaged_rejected = True
            raise DamagedDataError()


def write_json(path, data, **kw):
    """다 쓴 뒤에 바꿔 끼운다. 쓰는 도중에 읽는 쪽이 반쯤 쓴 파일을 보지 않는다."""
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    if _managed_data_path(path) and not _data_file_valid(path):
        _request_memo.damaged_rejected = True
        raise DamagedDataError()
    try:
        with open(tmp, "w") as f:
            json.dump(data, f, **kw)
        os.replace(tmp, path)
    finally:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        except OSError as e:
            print(f'agent-hud: could not remove temporary file: {e}', file=sys.stderr)
    if path in (os.path.join(CLAUDE_DIR, 'plugins', 'installed_plugins.json'),
                os.path.join(CLAUDE_DIR, 'plugins', 'known_marketplaces.json')):
        _invalidate_request({'installed_plugins', '_loaded_plugin_skills', '_plugin_skill_paths',
                             '_skill_root_index', 'skill_sources'})
    elif path == PROJECTS_FILE:
        _invalidate_request({'known_projects', '_project_skill_sources', 'skill_sources', '_skill_root_index'})
    elif path == globals().get('LINK_DIRS_FILE'):
        _invalidate_request({'link_dirs', 'skill_sources', '_skill_root_index'})
    elif globals().get('SETS_FILE') and path in (SETS_FILE, SETS_FILE + '.restore'):
        _invalidate_request({'_checkout_identity', '_project_skill_sources', 'skill_sources', '_skill_root_index'})


def remember_project(path):
    """이미 아는 프로젝트면 아무것도 하지 않는다. 발견할 때마다 시각을 갱신하면
    자동 발견된 폴더가 매번 목록 맨 위로 올라온다."""
    if path in ("/", HOME):
        return
    with _projects_lock:
        projects = read_json(PROJECTS_FILE, {})
        if path in projects:
            return
        projects[path] = time.time() - 86400        # 직접 연 프로젝트보다 뒤에 놓는다
        try:
            write_json(PROJECTS_FILE, projects)
        except Exception as e:
            print(f'agent-hud: could not save projects: {e}', file=sys.stderr)


def register_project(path):
    """Record a project dir as 'seen' so the dashboard can offer it in the project dropdown."""
    if path in ("/", HOME):
        return  # server's own cwd under launchd, not a real project
    with _projects_lock:
        projects = read_json(PROJECTS_FILE, {})
        projects[path] = time.time()
        try:
            write_json(PROJECTS_FILE, projects)
        except DamagedDataError:
            raise
        except Exception as e:
            print(f'agent-hud: could not save projects: {e}', file=sys.stderr)
    if os.path.isdir(path):
        remove_stale_skill_denies(path)


def unregister_project(path):
    """목록에서만 뺀다. 폴더와 그 안의 설정은 건드리지 않는다."""
    with _projects_lock:
        projects = read_json(PROJECTS_FILE, {})
        if not _data_file_valid(PROJECTS_FILE):
            raise DamagedDataError()
        if projects.pop(path, None) is None:
            return
        try:
            write_json(PROJECTS_FILE, projects)
        except DamagedDataError:
            raise
        except Exception as e:
            print(f'agent-hud: could not save projects: {e}', file=sys.stderr)


_project_repos_cache = {"paths": None, "at": 0, "value": {}}
_project_repos_lock = threading.Lock()
_cache_lock = threading.Lock()


def _cache_fresh(when, ttl, now, *, stamp=None, expected=None):
    return (stamp is None or stamp == expected) and now - when < ttl


def project_repos(projects):
    paths = tuple(projects)
    with _project_repos_lock:
        now = time.monotonic()
        if _project_repos_cache["paths"] == paths and _cache_fresh(_project_repos_cache["at"], 30, now):
            return dict(_project_repos_cache["value"])
        activity_module()
        from hud_activity.adapters import git_place
        roots = {}
        for path in sorted(paths, key=lambda x: (x.count(os.sep), x)):
            parents = [p for p in roots if path.startswith(p.rstrip(os.sep) + os.sep)]
            place = git_place(path)
            roots[path] = roots[max(parents, key=len)] if parents else (place[0] if place else path)
        _project_repos_cache.update(paths=paths, at=now, value=roots)
        return dict(roots)


def known_projects():
    # 지워진 디렉터리는 뺀다. 남겨두면 대시보드가 없는 폴더를 기본 선택해 빈 화면을 보인다.
    projects = read_json(PROJECTS_FILE, {})
    return sorted((p for p in projects if p not in ("/", HOME) and os.path.isdir(p)),
                  key=lambda p: -projects[p])


def default_project_dir(ctx):
    """The project a panel should assume when the browser hasn't picked one.
    Falls back to the most recently seen project rather than the server's own
    cwd (which is "/" when launchd starts it), so the UI never shows a bare
    "/" as if that meant something.
    """
    explicit = ctx.get("project_dir")
    if explicit:
        return explicit
    known = known_projects()
    return known[0] if known else PROJECT_DIR


def read_json(path, default=None):
    # 읽는 파일은 전부 JSON 객체다. [] 처럼 형식만 맞는 값을 그대로 넘기면 뒤따르는 .get()에서
    # 화면 전체가 실패하므로, 객체가 아니면 못 읽은 것과 똑같이 취급한다.
    cache = getattr(_request_memo, 'cache', None)
    installed = os.path.join(CLAUDE_DIR, 'plugins', 'installed_plugins.json')
    if cache is not None and path == installed and default is None:
        key = ('installed_plugins', (), ())
        if key not in cache:
            cache[key] = _read_json(path, default)
        return copy.deepcopy(cache[key])
    return _read_json(path, default)


def _read_json(path, default=None):
    try:
        with open(path) as f:
            data = json.load(f)
        if isinstance(data, dict):
            if _managed_data_path(path):
                with _damaged_lock:
                    _damaged_files.pop(os.path.abspath(os.fspath(path)), None)
            return data
        _damaged(path)
    except FileNotFoundError:
        if _managed_data_path(path):
            with _damaged_lock:
                _damaged_files.pop(os.path.abspath(os.fspath(path)), None)
    except (OSError, ValueError, UnicodeError, RecursionError):
        _damaged(path)
    return default if default is not None else {}


# 여기서는 새 버전이 있는지만 확인한다. 내려받는 건 사용자가 알림의 버튼을 눌렀을 때 brew가 하고
# (brew_update), git 설치본은 에이전트에게 맡길 문장을 복사해 준다. 근거는 docs/ADR.md 7번.
def _fetch_latest_release():
    req = urllib.request.Request(
        f"https://api.github.com/repos/{UPDATE_REPO}/releases/latest",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "agent-hud"},
    )
    with urllib.request.urlopen(req, timeout=5) as resp:
        data = json.loads(resp.read())
    return (data.get("tag_name") or "").lstrip("v") or None


def _update_wait(now=None):
    """마지막 확인에서 하루가 지날 때까지 남은 초. 서버가 다시 떠도(로그인, launchd 재시작)
    하루에 한 번보다 자주 나가지 않게 한다. 시계가 뒤로 가도 하루보다 오래 기다리지는 않는다."""
    last = read_json(UPDATE_CACHE_FILE).get("checked_at") or 0
    left = last + UPDATE_CHECK_INTERVAL_SEC - (time.time() if now is None else now)
    return min(UPDATE_CHECK_INTERVAL_SEC, max(0, left))


def _update_check_loop():
    # 항상 백그라운드 스레드에서만 돈다 — /api/state 요청 경로는 절대 네트워크를 기다리지 않는다.
    while True:
        time.sleep(_update_wait())
        latest = read_json(UPDATE_CACHE_FILE).get("latest")
        try:
            latest = _fetch_latest_release() or latest
        except Exception:
            pass  # 오프라인이면 조용히 넘어간다 — 대시보드 본 기능과 무관
        # 실패해도 시각은 남긴다. 요청은 이미 나갔으므로 하루 한 번이라는 약속에 포함된다.
        try:
            write_json(UPDATE_CACHE_FILE, {"latest": latest, "checked_at": time.time()})
        except Exception as e:
            print(f'agent-hud: could not save update cache: {e}', file=sys.stderr)


def pick_folder():
    """브라우저는 고른 폴더의 실제 경로를 페이지에 알려주지 않는다. 서버가 이 맥에서 돌고 있으니
    Finder의 폴더 고르기 창을 서버가 띄운다. 창을 띄울 수 없으면 None(경로를 직접 입력받는다),
    취소하면 ""."""
    if sys.platform != "darwin":
        return None
    try:
        r = subprocess.run(["osascript", "-e", "activate", "-e", "POSIX path of (choose folder)"],
                           capture_output=True, text=True, timeout=600)
    except Exception:
        return None
    if r.returncode:
        return "" if "-128" in r.stderr else None       # -128: 사용자가 취소했다
    return r.stdout.strip().rstrip("/") or "/"


def brew_prefix(path=__file__):
    """Homebrew로 설치됐으면 brew가 있는 접두 경로(/opt/homebrew 등), 아니면 None.
    formula가 server.py를 <접두>/Cellar/agent-hud/<버전>/libexec/에 둔다."""
    marker = os.sep + os.path.join("Cellar", "agent-hud") + os.sep
    here = os.path.realpath(path)
    if marker not in here:
        return None
    prefix = here.split(marker)[0]
    return prefix if os.path.isfile(os.path.join(prefix, "bin", "brew")) else None


_update_lock = threading.Lock()


def brew_update(prefix, latest):
    """버튼 한 번으로 Homebrew 설치본을 올린다. (ok, 오류 문장)을 돌려준다.
    파일을 바꾸는 건 brew다 -- 서버는 명령을 부르고 끝나면 새 코드로 다시 뜰 뿐이다.
    git으로 설치한 쪽은 코드를 고쳐 쓰고 있을 수 있어 이 경로를 열지 않는다(ADR 7번)."""
    if not _update_lock.acquire(blocking=False):
        return False, "already updating"
    try:
        brew = os.path.join(prefix, "bin", "brew")
        # upgrade 전에 update를 따로 부른다. brew는 24시간 안에 한 번 받은 탭을 다시 받지
        # 않아서, 릴리스 직후에는 upgrade만으로는 새 버전을 못 볼 수 있다.
        for cmd in ([brew, "update"], [brew, "upgrade", "agent-hud"]):
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
            if r.returncode != 0:
                tail = (r.stderr or r.stdout).strip().splitlines()
                return False, tail[-1] if tail else f"{cmd[1]} failed"
        r = subprocess.run([brew, "list", "--versions", "agent-hud"], capture_output=True, text=True, timeout=60)
        if all(newer(latest, v) for v in r.stdout.split()[1:]):
            return False, "Homebrew does not have the new version yet"
        return True, ""
    except Exception as e:
        return False, str(e)
    finally:
        _update_lock.release()


def restart_into(prefix):
    """brew가 새 코드를 깔았으니 같은 프로세스를 새 코드로 바꾼다. launchd 서비스로 떠 있어도
    PID가 그대로라 서비스가 끊기지 않는다. 열려 있는 탭이 알아서 새로고침하므로 새 탭은 열지 않는다."""
    time.sleep(1)  # 응답이 브라우저에 닿을 시간
    exe = os.path.join(prefix, "bin", "agent-hud")
    # 토큰 세기 도구가 아직 없으면 여기서 같이 준비한다. 사용자가 누른 업데이트라 네트워크를
    # 이미 쓰는 중이고, 새 설치본의 명령을 부르므로 그쪽 파이썬·데이터 폴더를 그대로 따른다.
    # 실패해도 업데이트는 끝난 것이니 다시 뜨는 것은 막지 않는다.
    if not _tokenizer_python():
        try:
            subprocess.run([exe, "tokens", "setup"], capture_output=True, text=True,
                           timeout=SETUP_VENV_SECONDS + SETUP_PIP_SECONDS + 300)
        except Exception:
            pass
    os.environ["AGENT_HUD_NO_BROWSER"] = "1"
    os.execv(exe, [exe])


def start_in_background():
    """`agent-hud open`이 서버가 꺼져 있을 때 부른다. Homebrew 설치본이면 서비스를 켜서 로그인할
    때도 뜨게 하고, 아니면 이 파일을 셸과 떨어진 프로세스로 띄운다."""
    prefix = brew_prefix()
    if prefix:
        subprocess.run([os.path.join(prefix, "bin", "brew"), "services", "start", "agent-hud"],
                       capture_output=True, timeout=120)
        return
    subprocess.Popen([sys.executable, os.path.abspath(__file__)], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     env=dict(os.environ, AGENT_HUD_NO_BROWSER="1"))


def newer(a, b):
    """a가 b보다 새 버전인가. 설치본이 저장해 둔 최신 버전보다 앞서 있으면(확인은 하루 한 번이다)
    알림을 띄우지 않아야 한다."""
    v = lambda s: tuple(int(x) for x in re.findall(r"\d+", s or ""))
    return v(a) > v(b)


def collect_update(ctx):
    cached = read_json(UPDATE_CACHE_FILE, {})
    latest = cached.get("latest")
    return {
        "panel": "update",
        "version": VERSION,
        "latest": latest,
        "has_update": newer(latest, VERSION),
        "repo": UPDATE_REPO,
        "brew": bool(brew_prefix()),
        # Homebrew 설치본과 install.sh 서비스가 같이 돌면 같은 데이터 폴더를 함께 쓴다. HUD가 끄지는 않는다.
        "old_service": bool(brew_prefix()) and os.path.isfile(
            os.path.join(HOME, "Library", "LaunchAgents", "com.agent-hud.plist")),
    }


def collect_groups(ctx):
    project_dir = default_project_dir(ctx)
    try:
        with _try_group_transaction() as acquired:
            if acquired:
                _sync_worktree_records(project_dir)
    except (OSError, ValueError) as e:
        print(f'agent-hud: could not sync worktree records: {e}', file=sys.stderr)
    enabled, has_local = plugin_state(project_dir)
    installed = known_plugin_names()
    sets = read_sets()
    assigned = read_json(SETS_FILE, {}).get(project_dir, "")
    sources = skill_sources(project_dir)
    plugin_sources = _plugin_skill_paths()
    installed_skills = _loaded_plugin_skills()
    install_paths = {name: (entries[0] if entries else {}).get("installPath", "") for name, entries in read_json(
        os.path.join(CLAUDE_DIR, "plugins", "installed_plugins.json")).get("plugins", {}).items()}
    choices = skill_candidates()
    loose_for_confirmation = set(loose_claude_skills(project_dir))
    groups = []

    def plugin_member(name, entry, flat):
        chosen = entry.get("plugin_skills", {}).get(name, {})
        split = name in flat["split"]
        mine = [sk for sk, plugin in flat["expanded"].items() if plugin == name]
        return {"name": name, "kind": "plugin", "mode": "exclude" if name in entry.get("excluded", ()) else "always",
                "on": bool(enabled.get(name, False)) or bool(mine) and all(_skill_path_state(
                    project_dir, ".claude/skills", sk, flat["sources"][sk]) in ("linked", "original", "occupied")
                    for sk in mine),
                "split": split,
                # 나눠 켜면 플러그인이 꺼지므로 스킬 말고 함께 꺼지는 것의 이름
                "parts": [part["name"] for part in plugin_components(install_paths.get(name, ""))] if split else [],
                "skills": [{"name": sk, "mode": chosen.get(sk, "always"),
                            "manual_only": _manual_only(os.path.join(path, "SKILL.md")),
                            # 나눠 켜면 내장 스킬과 같은 이름은 별칭으로 부른다
                            "alias": next((link for link, orig in flat["aliased"].items()
                                           if orig == sk and flat["expanded"][link] == name), None)}
                           for sk, path in sorted(installed_skills.get(name, {}).items())]
                          + [{"name": sk, "mode": mode, "manual_only": False, "missing": True}
                             for sk, mode in sorted(chosen.items()) if sk not in installed_skills.get(name, {})]}

    for gname, entry in sets.items():
        flat = _expand_group(project_dir, entry)
        whole = _whole_plugin_paths(entry, installed_skills)
        pinned = entry.get("sources", {})
        excluded, manual = entry.get("excluded", ()), entry.get("manual", ())
        gone_skill = lambda sk: not (pinned.get(sk) or sources.get(sk)) or not _skill_file_readable(pinned.get(sk) or sources.get(sk))
        groups.append({
            "name": gname,
            "assigned": gname == assigned,
            "instructions": entry.get("instructions", ""),
            "agy_plugins": entry.get("agy_plugins"),
            "codex_plugins": entry.get("codex_plugins"),
            "confirm_claude_managed": ".claude/skills" in link_dirs(project_dir),
            "confirm_excluded_skills": sorted(loose_for_confirmation - set(flat["skills"])),
            "status": _task_group_status(project_dir, entry=entry) if gname == assigned else None,
            # 지금 설치돼 있지 않은 구성원도 보여서 그룹에서 뺄 수 있게 한다
            "members": [plugin_member(m, entry, flat) if m in installed else
                        {"name": m, "kind": "plugin", "mode": "exclude" if m in excluded else "always", "on": False,
                         "split": False, "parts": [], "skills": [], "missing": True} for m in entry["plugins"]]
                     + [{"name": sk, "kind": "skill", "source": "", "mode": "exclude" if sk in excluded else "always",
                         "plugin_skill": False, "manual_only": False, "on": False, "missing": True}
                        if gone_skill(sk) else
                        {"name": sk, "kind": "skill", "source": pinned.get(sk) or sources[sk],
                         "mode": "exclude" if sk in excluded else "manual" if sk in manual else "always",
                         "plugin_skill": local_path(pinned.get(sk) or sources[sk]) in whole,
                         "manual_only": _manual_only(os.path.join(pinned.get(sk) or sources[sk], "SKILL.md")),
                         "on": all(_skill_path_state(project_dir, d, sk, pinned.get(sk) or sources[sk]) in ("linked", "original")
                                   for d in link_dirs(project_dir))} for sk in entry["skills"]],
            # 속 스킬 설정이 있는데 .claude/skills를 관리하지 않으면 적용 때 그 설정은 쓰이지 않는다
            "split_blocked": ".claude/skills" not in link_dirs(project_dir) and any(
                entry.get("plugin_skills", {}).get(p) for p in _included(entry, "plugins")),
            "override_drift": _override_drift(project_dir, entry) if gname == assigned and (
                _task_group_status(project_dir, entry=entry)["definition"] == "current") else [],
            "still_visible": _still_visible(project_dir, entry) if gname == assigned else {},
            "codex_command": _codex_command(project_dir, entry) if gname == assigned else "",
        })
    markets = read_json(os.path.join(CLAUDE_DIR, "plugins", "known_marketplaces.json"))
    candidates = []
    for name in sorted(installed):
        plugin, _, market = name.rpartition("@")
        root = install_paths.get(name, "")
        info = read_json(os.path.join(root, ".claude-plugin", "plugin.json")) if root else {}
        location = (markets.get(market) or {}).get("installLocation")
        listed = read_json(os.path.join(location, ".claude-plugin", "marketplace.json")).get("plugins", []) if location else []
        market_info = next((item for item in listed if item.get("name") == plugin), {})
        candidates.append({"kind": "plugin", "name": name, "description": info.get("description") or market_info.get("description") or "", "origin": "plugin", "source": None})
    project_sources = {local_path(folder) for _, folder, _ in _project_skill_sources()}
    for name, dirs in sorted(choices.items()):
        for directory in dirs:
            path = local_path(directory)
            origin = "plugin" if path in plugin_sources else "project" if path in project_sources else "personal"
            candidates.append({"kind": "skill", "name": name, "description": " ".join(_skill_meta(os.path.join(directory, "SKILL.md"), name)[1].split()),
                               "origin": origin, "source": directory if len(dirs) > 1 else None,
                               "label": directory.replace(HOME, "~", 1)})
    for candidate in candidates:
        candidate["groups"] = [group["name"] for group in groups if any(
            member["kind"] == candidate["kind"] and member["name"] == candidate["name"] for member in group["members"])]
    return {"title": "Groups", "groups": groups, "add_candidates": candidates,
            "all_plugins": sorted(installed), "all_skills": sorted(sources),
            "skill_choices": {n: [{"source": d, "label": d.replace(HOME, "~", 1)} for d in dirs]
                              for n, dirs in choices.items() if len(dirs) > 1},
            # 그룹에 담을 수 있는 플러그인 밖 스킬. 같은 이름의 다른 파일은 source로 가른다
            "loose_skills": [{"name": n, "source": d if len(dirs) > 1 else None, "label": d.replace(HOME, "~", 1),
                              "manual_only": _manual_only(os.path.join(d, "SKILL.md"))}
                             for n, dirs in sorted(choices.items()) for d in dirs if local_path(d) not in plugin_sources],
            "assigned": assigned, "project_dir": project_dir, "known_projects": known_projects(),
            "project_groups": {p: g for p, g in read_json(SETS_FILE, {}).items() if g}}


def _override_drift(project_dir, entry):
    """적용한 그룹이 정한 skillOverrides와 지금 값이 다른 스킬 -> [{name, expected, actual}]. 값은 항상·이름 칠 때만·제외로 적는다."""
    # .claude/skills 를 관리하지 않으면 적용이 Claude 설정을 쓰지 않으므로 비교할 것이 없다
    if ".claude/skills" not in link_dirs(project_dir):
        return []
    flat = _expand_group(project_dir, entry)
    overrides = skill_overrides(project_dir)[0]
    mode = lambda value: {None: "always", "on": "always", "user-invocable-only": "manual", "off": "exclude"}.get(value, value)
    out = []
    for name in sorted(loose_claude_skills(project_dir)):
        # 적용이 쓰는 값과 같다: 그룹 스킬은 항상·이름 칠 때만, 그룹에 없거나 제외한 스킬은 제외
        expected = ("manual" if name in flat["manual"] else "always") if name in flat["skills"] else "exclude"
        actual = mode(overrides.get(name))
        if actual != expected:
            out.append({"name": name, "expected": expected, "actual": actual})
    return out


def _outside_group(project_dir, entry):
    """스킬 폴더에서 찾은 것 중 그룹에 없는 항목."""
    sources = skill_sources(project_dir)
    flat = _expand_group(project_dir, entry)
    group = {sk: [flat["sources"].get(sk) or sources.get(sk)] for sk in flat["skills"]}
    for plugin in flat["plugins"]:
        for sk, path in plugin_skills().get(plugin, {}).items():
            group.setdefault(sk, []).append(path)
    # 이름만 같은 다른 파일은 그룹 것이 아니다
    return [hit for hit in _skill_root_index(project_dir).values()
            if not any(d and _same_skill_file(hit["path"], os.path.join(d, "SKILL.md")) for d in group.get(hit["name"], ()))]


def _still_visible(project_dir, entry):
    """그룹에 없는데 다른 에이전트가 계속 읽는 스킬 -> {에이전트: [이름]}. 그룹은 Claude Code에서만
    나머지를 끈다. 다른 에이전트의 끄기 설정은 전역이라 프로젝트 하나를 위해 바꾸지 않는다."""
    codex_rules, by_name_off = _skills_disabled_elsewhere(project_dir)
    out = {}
    for hit in _outside_group(project_dir, entry):
        for a in hit["agents"]:
            if a != "Claude Code" and not ((a == "Codex" and not _codex_skill_enabled(codex_rules, hit["name"], hit["real"])) or hit["name"] in by_name_off.get(a, ())):
                out.setdefault(a, set()).add(hit["name"])
    return {a: sorted(out[a]) for a in SKILL_AGENTS if a in out}


def _codex_command(project_dir, entry, detail=False):
    """그룹 밖 스킬을 그 실행에서만 끄는 Codex 명령. 끌 것이 없으면 빈 문자열.
    Codex 0.166·0.177.4 측정: 프로젝트 config.toml의 skills.config는 전역 스킬을 끄지 못하고 실행 시 -c는 끈다.
    0.177.4 실측(controls.md C4-C8): -c·-p 모두 사용자의 기존 규칙에 합쳐지고 -c가 가장 우선한다. 그래서 끌 스킬만
    적는다. 사용자 규칙을 다시 적으면 -p 프로필이 켠 스킬을 -c의 옛 「끔」이 덮어쓴다.
    detail=True 면 (명령, Codex가 읽는 그룹 밖 스킬 수)를 돌려준다."""
    rules = _codex_skill_rules()
    hits = [hit for hit in _outside_group(project_dir, entry) if "Codex" in hit["agents"]]
    off = {p for hit in hits for p in hit["codex_paths"] if _codex_skill_enabled(rules, hit["name"], p)}
    command = ""
    if off:
        value = ",".join(f"{{path={json.dumps(p, ensure_ascii=False)},enabled=false}}" for p in sorted(off))
        command = f"cd {shlex.quote(project_dir)} && codex -c {shlex.quote(f'skills.config=[{value}]')}"
    return (command, len(hits)) if detail else command


def _agy_path_rule_matches(path, rule):
    """Match whole path components for an agy path exclusion."""
    return path == rule or path.endswith("/" + rule.lstrip("/"))


def _agy_links(project_dir, wanted, rows):
    """그룹 스킬 {이름: 원본 실제 경로} 중 agy 가 못 읽는 것을 가른다.
    missing: 프로젝트 .agents/skills 에 링크가 없거나 SKILL.md 만 작업 폴더 밖을 가리켜 읽히지 않는 것.
    outside: 폴더 링크가 작업 폴더 밖을 가리켜 agy 를 --add-dir 로 띄워야 보이는 것({이름: 대상의 부모 폴더}).
    스킬 행(rows)에서 agy 가 이미 읽는 같은 원본(전역 폴더 등)은 어느 쪽도 아니다.
    플러그인에서 펼친 스킬은 .agents/skills 에 연결되지 않는다."""
    seen = {(s["folder"], s["real_source"]) for row in rows for s in row["skills"] if "Antigravity" in s["agents"]}
    rules = _agy_project_exclusions(project_dir, ".agents/skills.json")
    missing, outside = [], {}
    for name, source in wanted.items():
        link = os.path.join(project_dir, ".agents", "skills", name)
        if (name, source) in seen:
            continue
        md = os.path.join(source, "SKILL.md") if source else ""
        runtime_name = _frontmatter(md)[0] if md and os.path.isfile(md) else name
        if any(("/" not in rule and rule == runtime_name) or ("/" in rule and _agy_path_rule_matches(link, rule)) for rule in rules):
            missing.append(name)
            continue
        if not os.path.isfile(os.path.join(link, "SKILL.md")) or os.path.realpath(link) != source:
            missing.append(name)
        elif _outside_workdir(link, project_dir):
            parent = os.path.dirname(os.path.realpath(link))
            # 추가 폴더가 폴더 링크의 대상만 품고 SKILL.md 가 그 밖을 가리키면 그 조합은 실측이 없어 읽힌다고 안내하지 않는다
            if _outside_workdir(os.path.join(link, "SKILL.md"), parent):
                missing.append(name)
            else:
                outside[name] = parent
        elif _outside_workdir(os.path.join(link, "SKILL.md"), project_dir):
            missing.append(name)    # 폴더는 안이고 SKILL.md 만 밖: 추가 폴더로 읽히는지 실측이 없다
    return missing, outside


def _agy_command(project_dir, add_dirs):
    """작업 폴더 밖을 가리키는 그룹 링크를 agy 가 읽게 하는 실행 명령(복사만 하고 HUD 는 실행하지 않는다)."""
    if not add_dirs:
        return ""
    return f"cd {shlex.quote(project_dir)} && agy " + " ".join(f"--add-dir {shlex.quote(d)}" for d in add_dirs)


def _frontmatter(path):
    """Pull name/description out of a SKILL.md-style YAML frontmatter without a YAML dep.
    Handles both inline ("description: foo") and folded block scalars
    ("description: >" followed by indented lines), which is how most SKILL.md
    files in the wild write a multi-line description.
    """
    name, desc = os.path.splitext(os.path.basename(path))[0], ""
    try:
        with open(path, encoding="utf-8") as f:
            head = f.read(4000)
        if head.startswith("---"):
            lines = head.split("---", 2)[1].splitlines()
            i = 0
            while i < len(lines):
                line = lines[i]
                if line.startswith("name:"):
                    name = line.split(":", 1)[1].strip().strip('"')
                elif line.startswith("description:"):
                    rest = line.split(":", 1)[1].strip()
                    if rest in (">", "|", ">-", "|-", ""):
                        parts = []
                        i += 1
                        while i < len(lines) and (lines[i][:1] in (" ", "\t")):
                            parts.append(lines[i].strip())
                            i += 1
                        desc = " ".join(parts)
                        continue
                    desc = rest.strip('"')
                i += 1
    except Exception:
        pass
    return name, desc


# 공개 명세(agentskills.io/specification)가 정한 제약. 어기면 도구가 스킬을 무시할 수
# 있지만 **위반이 곧 로드 실패는 아니다** — 상한을 넘고도 잘 읽히는 스킬을 실제로 봤다.
# 그래서 화면에서도 "안 읽힘"이 아니라 "명세 위반"이라고 부른다.
SKILL_NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
DESC_MAX = 1024
META_READ_MAX = 1_000_000     # 닫는 ---가 안 나오는 파일에서 멈추는 상한


def _skill_meta(path, folder):
    """SKILL.md를 한 번 읽어 (표시 이름, 설명, 명세 위반 목록)."""
    name, desc, issues = folder, "", []
    lines, closed = [], False
    try:
        with open(path, encoding="utf-8") as f:
            first = f.readline(META_READ_MAX)
            if first.rstrip() != "---":
                return name, desc, [{"code": "no_frontmatter"}]
            size = len(first)
            # 경계는 줄 단위다(설명 안의 `---`는 경계가 아니다). 닫는 줄을 못 보면 상한까지만 읽고 멈춘다.
            while size < META_READ_MAX:
                line = f.readline(META_READ_MAX - size)
                if not line:
                    break
                size += len(line)
                if line.rstrip() == "---" and (line.endswith("\n") or size < META_READ_MAX):
                    closed = True
                    break
                lines.append(line.rstrip("\n"))
    except Exception:
        return name, desc, [{"code": "unreadable"}]
    if not closed:      # 닫히지 않았거나 상한에서 잘렸다: 설명이 어디까지인지 모른다
        return name, desc, [{"code": "frontmatter_unclosed"}]
    declared = None
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("name:"):
            declared = line.split(":", 1)[1].strip().strip('"\'')
        elif line.startswith("description:"):
            rest = line.split(":", 1)[1].strip()
            if rest in (">", "|", ">-", "|-", ""):
                parts = []
                i += 1
                while i < len(lines) and (lines[i][:1] in (" ", "\t")):
                    parts.append(lines[i].strip())
                    i += 1
                desc = " ".join(parts)
                continue
            desc = rest.strip('"\'')
        i += 1
    if declared:
        name = declared
        if not SKILL_NAME_RE.match(declared) or len(declared) > 64:
            issues.append({"code": "name_format", "name": declared})
        elif declared != folder:
            issues.append({"code": "name_mismatch", "name": declared, "folder": folder})
    else:
        issues.append({"code": "name_missing"})
    if not desc.strip():
        issues.append({"code": "desc_missing"})
    elif len(desc) > DESC_MAX:
        issues.append({"code": "desc_long", "len": len(desc)})
    return name, desc, issues


def _list_agents(dir_path):
    out = []
    if os.path.isdir(dir_path):
        for fn in sorted(os.listdir(dir_path)):
            if fn.endswith(".md"):
                path = os.path.join(dir_path, fn)
                name, desc = _frontmatter(path)
                out.append({"name": name, "desc": desc, "path": path})
    return out


def _list_skills(found):
    """{스킬 폴더 이름: 경로}를 스킬 행으로. 플러그인은 Claude Code가 실제로 싣는 스킬만 넘긴다."""
    out = []
    for sid, path in sorted(found.items()):
        name, desc, issues = _skill_meta(os.path.join(path, "SKILL.md"), sid)
        out.append({"id": sid, "name": name, "desc": desc, "path": path, "issues": issues})
    return out


READABLE_PATHS = set()  # populated by collect_instructions, checked by /api/content


# 프로젝트 루트 기준 (경로, 이 파일을 읽는 도구). '/'로 끝나면 디렉터리를 훑는다.
# AGENTS.md로 수렴하는 중이지만(30개 이상 도구가 읽는다) Claude Code는 CLAUDE.md만
# 읽고, 도구 고유 파일도 여전히 남아 있다 -- 그래서 드리프트가 생긴다.
# 경로 출처: github.com/intellectronica/ruler (도구별 출력 경로표), 각 도구 공식 문서.
INSTRUCTION_SOURCES = [
    ("CLAUDE.local.md", "Claude Code"),
    ("AGENTS.md", "Codex · Cursor · Zed +"),
    ("AGENTS.override.md", "Codex (replaces AGENTS.md)"),
    ("AGENT.md", "Amp (legacy)"),
    (".clinerules", "Cline"),
    (".cursorrules", "Cursor (legacy)"),
    (".cursor/rules/", "Cursor"),
    (".windsurfrules", "Windsurf"),
    (".roorules", "Roo Code"),
    (".roo/rules/", "Roo Code"),
    ("GEMINI.md", "Antigravity"),
    ("QWEN.md", "Qwen Code"),
    ("CONVENTIONS.md", "Aider"),
    ("CRUSH.md", "Crush"),
    ("WARP.md", "Warp"),
    (".goosehints", "Goose"),
    (".continuerules", "Continue"),
    (".continue/rules/", "Continue"),
    (".junie/guidelines.md", "Junie"),
    (".junie/rules/", "Junie"),
    (".aiassistant/rules/", "JetBrains AI"),
    (".kiro/steering/", "Kiro"),
    (".amazonq/rules/", "Amazon Q"),
    (".augment/rules/", "Augment"),
    (".augment-guidelines", "Augment (legacy)"),
    (".trae/rules/", "Trae"),
    (".openhands/microagents/", "OpenHands"),
    (".idx/airules.md", "Firebase Studio"),
    (".github/copilot-instructions.md", "Copilot"),
    (".github/instructions/", "Copilot"),
]

RULE_EXTS = (".md", ".mdc", ".txt", ".yaml", ".yml")


# `@경로` 가져오기는 Claude Code만 따른다 (Codex·Antigravity는 글자로만 본다, ADR 참고).
# 그래서 이 이름의 파일에서만 해석한다. 다른 도구끼리 같은 내용을 쓰는 방법은 심볼릭 링크뿐이다.
_IMPORT_FILES = {"CLAUDE.md", "CLAUDE.local.md"}


# Claude Code v2.1.314에서 센티널 파일로 측정한 규칙: 문장 속 @도 읽고, 코드 블록·코드 스팬·따옴표는
# 건너뛰고, 공백은 역슬래시로 적고, 앞 글자가 붙은 me@x 는 아니고, 네 단계까지 따라간다.
_IMPORT_RE = re.compile(r"(?:^|(?<=\s))@((?:\\ |[^\s\\])+)")
_FENCE_RE = re.compile(r"\s{0,3}(`{3,}|~{3,})")
_CODE_SPAN_RE = re.compile(r"(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)")  # 짝이 맞는 백틱만
MAX_IMPORT_HOPS = 4


def _strip_block_html_comments(text):
    """줄 맨 앞에서 시작하는 HTML 주석을 뺀다. 코드 블록 안은 그대로 둔다(공식 문서, 측정)."""
    out, fence, comment = [], None, False
    for line in text.splitlines(keepends=True):
        if comment:
            comment = "-->" not in line
            continue
        m = _FENCE_RE.match(line)
        if fence:
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not line[m.end():].strip():
                fence = None
        elif m:
            fence = m.group(1)
        elif line.lstrip().startswith("<!--"):
            head, sep, rest = line.partition("-->")
            comment = not sep
            if rest.strip():
                out.append(rest)
            continue
        out.append(line)
    return "".join(out)


def _import_targets(path):
    """path 에 적힌 @가져오기 -> [{path, ok}]. 줄 맨 앞인데 없는 파일은 깨진 연결로 남기고,
    문장 속인데 없는 파일은 그냥 글자로 본다(\"ask @someone\")."""
    targets, fence = [], None
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in _strip_block_html_comments(f.read()).splitlines(keepends=True):
                m = _FENCE_RE.match(line)
                if fence:
                    if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not line[m.end():].strip():
                        fence = None
                    continue
                if m:
                    fence = m.group(1)
                    continue
                for im in _IMPORT_RE.finditer(_CODE_SPAN_RE.sub(" ", line)):
                    raw = im.group(1)
                    if raw[0] in "\"'":
                        continue
                    t = os.path.expanduser(raw.replace("\\ ", " "))
                    if not os.path.isabs(t):
                        t = os.path.normpath(os.path.join(os.path.dirname(path), t))
                    ok = os.path.isfile(t)
                    if ok or im.start() == 0:
                        targets.append({"path": t, "ok": ok})
    except OSError:
        return []
    return targets


def _link_info(path, imported=False):
    """파일이 다른 파일과 어떻게 이어져 있는지. 심볼릭 링크 → 대상, @가져오기 → 대상 목록,
    둘 다 아니면 None(독립 파일). 어느 쪽이 원본인지는 판단하지 않는다.
    imported: Claude Code가 이미 가져온 파일이라 이름과 상관없이 @를 해석한다."""
    if os.path.islink(path):
        target = os.readlink(path)
        if not os.path.isabs(target):
            target = os.path.normpath(os.path.join(os.path.dirname(path), target))
        return {"kind": "symlink", "target": target, "ok": os.path.isfile(target)}
    if not os.path.isfile(path) or not (imported or os.path.basename(path) in _IMPORT_FILES):
        return None
    targets = _import_targets(path)
    return {"kind": "import", "targets": targets} if targets else None


def _with_link_targets(rows):
    """링크·@가 가리키는 파일 중 아직 행이 없는 것을 뒤에 행으로 더한다. 가져온 파일 안의 @도
    네 단계까지 따라간다. 어느 행을 거쳐 닿았는지는 via에 적는다. 없는 대상은 행으로 만들지 않는다
    (가리키는 쪽 뱃지가 이미 말한다)."""
    rows = list(rows)
    by_path = {r["path"]: r for r in rows}
    hops = {}
    queue = deque(rows)
    while queue:
        r = queue.popleft()
        link = r.get("link")
        if not link:
            continue
        is_import = link["kind"] == "import"
        hop = hops.get(r["path"], 0)
        if is_import and hop >= MAX_IMPORT_HOPS:
            continue
        read_by_claude = is_import or r["path"] in hops or os.path.basename(r["path"]) in _IMPORT_FILES
        for t in ([link["target"]] if not is_import else [x["path"] for x in link["targets"]]):
            if not os.path.isfile(t):
                continue
            row = by_path.get(t)
            if row is None:
                row = by_path[t] = _file_row(t, t, "")
                row["via"] = []
                rows.append(row)
                queue.append(row)
            if "via" in row:
                row["via"].append(r["name"])
            if read_by_claude:
                hops.setdefault(t, hop + 1 if is_import else hop)
                if not row.get("link"):
                    row["link"] = _link_info(t, imported=True)
                    if row["link"] and row not in queue:    # 이미 지나간 행이면 다시 본다
                        queue.append(row)
    return rows


MANAGED_SETTINGS = ("/Library/Application Support/ClaudeCode/managed-settings.json" if sys.platform == "darwin"
                    else "/etc/claude-code/managed-settings.json")


def claude_md_excludes(project_dir):
    """이 프로젝트에 적용되는 claudeMdExcludes -> 정규식 목록. 설정 계층의 배열은 합쳐진다(공식 문서)."""
    patterns = []
    for f in (MANAGED_SETTINGS, os.path.join(CLAUDE_DIR, "settings.json"),
              os.path.join(project_dir, ".claude", "settings.json"),
              os.path.join(project_dir, LOCAL_SETTINGS)):
        v = read_json(f).get("claudeMdExcludes")
        if isinstance(v, list):
            patterns += [_glob_regex(p) for p in v if isinstance(p, str)]
    return patterns


def _glob_regex(pattern):
    """절대 경로에 맞추는 glob. ** 는 폴더 경계를 넘고 * 와 ? 와 [abc] 는 넘지 않는다."""
    rx = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*", "?": "[^/]"}
    def part_rx(part):
        if part in rx:
            return rx[part]
        if len(part) > 2 and part[0] == "[" and part[-1] == "]":
            body = part[1:-1]
            return "[" + ("^/" + re.escape(body[1:]) if body[0] == "!" else re.escape(body)) + "]"
        return re.escape(part)
    return re.compile("".join(part_rx(p) for p in re.split(r"(\*\*/|\*\*|\*|\?|\[[^\]/]+\])", pattern)))


def _claude_excluded(path, patterns):
    """링크는 링크 경로와 대상 경로 어느 쪽으로도 제외된다(공식 문서)."""
    return any(p.fullmatch(q) for p in patterns for q in (path, os.path.realpath(path)))


def _external_imports_approved(project_dir):
    """프로젝트 밖 @가져오기를 사용자가 승인했는지. 문서화되지 않은 ~/.claude.json 키라 없으면 미승인으로 본다."""
    state = read_json(os.path.join(HOME, ".claude.json"), {})
    projects = state.get("projects") if isinstance(state, dict) else None
    entry = projects.get(os.path.abspath(project_dir)) if isinstance(projects, dict) else None
    return isinstance(entry, dict) and entry.get("hasClaudeMdExternalIncludesApproved") is True


def _imports_of(path, depth=0, excludes=(), seen=None, inside=None, pending=None):
    """path 와 그 @가져오기 대상(있는 것만, 네 단계까지). 링크는 대상 파일로 풀고 상대 경로도
    대상 파일 기준이다(측정). 제외된 파일은 그 @대상까지 읽히지 않는다.
    inside: 프로젝트 밖 가져오기가 승인되지 않았으면 그 폴더 경로. 밖을 가리키는 대상은 안 읽힌다."""
    real = os.path.realpath(path)
    seen = set() if seen is None else seen
    if real in seen or (real != pending and not os.path.isfile(real)) or _claude_excluded(path, excludes):
        return []
    seen.add(real)
    out = [real]
    if depth < MAX_IMPORT_HOPS:
        for t in _import_targets(real):
            if (t["ok"] or os.path.realpath(t["path"]) == pending) and (inside is None or os.path.realpath(t["path"]).startswith(inside)):
                out += _imports_of(t["path"], depth + 1, excludes, seen, inside, pending)
    return out


def _dirs_from_root(project_dir):
    """파일시스템 루트부터 project_dir 까지."""
    out, cur = [], os.path.abspath(project_dir)
    while True:
        out.append(cur)
        parent = os.path.dirname(cur)
        if parent == cur:
            return out[::-1]
        cur = parent


def _frontmatter_text(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            m = re.match(r"---\s*\n(.*?)\n---", f.read(8192), re.S)
    except OSError:
        return ""
    return m.group(1) if m else ""


def _claude_rules(folder):
    """시작 때 읽는 규칙: 하위 폴더까지의 .md 중 paths 가 없는 것(측정)."""
    out, visited = [], set()
    for cur, subs, files in os.walk(folder, followlinks=True):
        real = os.path.realpath(cur)
        if real in visited:     # 순환 링크
            subs[:] = []
            continue
        visited.add(real)
        subs.sort()
        out += [os.path.join(cur, f) for f in sorted(files)
                if f.endswith(".md") and not re.search(r"^paths\s*:", _frontmatter_text(os.path.join(cur, f)), re.M)]
    return out


def _claude_instructions(project_dir):
    """전역, 그리고 파일시스템 루트부터 프로젝트까지 폴더마다(측정, v2.1.314). 프로젝트 쪽 CLAUDE 파일이
    하나도 없으면 AGENTS.md를 대신 읽는다. 전역 CLAUDE.md와 규칙은 이 판정에 들어가지 않는다."""
    dirs = _dirs_from_root(project_dir)
    names = (("CLAUDE.md",), (".claude", "CLAUDE.md"), ("CLAUDE.local.md",))
    has_claude = any(os.path.isfile(os.path.join(d, *n)) for d in dirs if d != HOME for n in names)
    approved = _external_imports_approved(project_dir)
    allowed = (os.path.realpath(project_dir) + os.sep, os.path.realpath(CLAUDE_DIR) + os.sep)

    def rules_of(folder):
        # 규칙 폴더 밖을 가리키는 링크(파일이든 폴더든)는 프로젝트 밖이면 승인이 있어야 읽힌다(공식 문서)
        own = os.path.join(os.path.realpath(os.path.dirname(folder)), os.path.basename(folder)) + os.sep
        return [f for f in _claude_rules(folder) if approved or os.path.realpath(f).startswith((own,) + allowed)]

    out = [os.path.join(CLAUDE_DIR, "CLAUDE.md")] + _claude_rules(os.path.join(CLAUDE_DIR, "rules"))
    for d in dirs:
        out += [os.path.join(d, "CLAUDE.md"), os.path.join(d, ".claude", "CLAUDE.md")]
        if not has_claude:
            out += [os.path.join(d, "AGENTS.md"), os.path.join(d, ".claude", "AGENTS.md")]
        out += rules_of(os.path.join(d, ".claude", "rules")) + [os.path.join(d, "CLAUDE.local.md")]
    return out


MAX_AGY_LINK_DEPTH = 16     # 문서에 한도가 없다. 사슬이 길어도 집계가 죽지 않게 하는 안전장치다.


def _agy_expand(path, seen, depth=0):
    """@[이름](경로)는 본문에 넣는다. @이름 은 참조일 뿐이다(측정, 공식 문서)."""
    real = os.path.realpath(path)
    if real in seen or depth > MAX_AGY_LINK_DEPTH or not os.path.isfile(real):
        return []
    seen.add(real)
    out = [real]
    try:
        with open(real, encoding="utf-8", errors="replace") as f:
            for rel in re.findall(r"@\[[^\]]*\]\(([^)\s]+)\)", f.read(INSTRUCTION_READ_MAX)):
                t = os.path.expanduser(rel)
                out += _agy_expand(t if os.path.isabs(t) else os.path.join(os.path.dirname(real), t), seen, depth + 1)
    except OSError:
        pass
    return out


def _antigravity_instructions(project_dir):
    """시작 폴더의 지침 4종과 trigger: always_on 규칙(agy 측정), 전역 지침과 규칙(공식 문서)."""
    gem = os.path.join(HOME, ".gemini")
    P = lambda *a: os.path.join(project_dir, *a)
    files = [os.path.join(gem, "GEMINI.md"), os.path.join(gem, "AGENTS.md"),
             os.path.join(gem, "config", "GEMINI.md"), os.path.join(gem, "config", "AGENTS.md")]
    rule_dirs = [os.path.join(gem, "config", "rules")]
    files_after = [P("AGENTS.md"), P("GEMINI.md"), P(".agents", "AGENTS.md"), P(".agents", "GEMINI.md")]
    rule_dirs_after = [P(".agents", "rules"), P(".agent", "rules")]
    def always_on(folder):
        try:
            names = sorted(os.listdir(folder))
        except OSError:
            return []
        return [os.path.join(folder, n) for n in names if n.endswith(".md")
                and re.search(r"^trigger\s*:\s*always_on\s*$", _frontmatter_text(os.path.join(folder, n)), re.M)]
    out, seen = [], set()
    for f in files + [r for d in rule_dirs for r in always_on(d)] + files_after + [r for d in rule_dirs_after for r in always_on(d)]:
        out += _agy_expand(f, seen)
    return out


def _file_size(path):
    try:
        return os.path.getsize(path)
    except OSError:     # 확인과 읽기 사이에 지워진 파일
        return 0


def _first_nonempty(*paths):
    for p in paths:
        if os.path.isfile(p) and _file_size(p) > 0:
            return [p]
    return []


def _codex_config():
    """Codex 사용자 설정. Python 3.11 전이거나 파일이 없거나 깨졌으면 빈 값으로 본다."""
    home = os.environ.get("CODEX_HOME") or os.path.join(HOME, ".codex")
    try:
        import tomllib
        with open(os.path.join(home, "config.toml"), "rb") as f:
            return tomllib.load(f)
    except (ImportError, FileNotFoundError):
        return {}
    except (OSError, ValueError) as e:
        print(f"Codex 설정을 읽지 못했습니다: {e}", file=sys.stderr)
        return {}


def _codex_toml_patch(text, path, value):
    """Edit one Codex boolean without reserializing other TOML or whitespace.

    This is a text primitive only: callers must still plan ownership, approval,
    atomic replacement and recovery before applying its result to disk.
    """
    try:
        import tomllib
        from tomllib import _parser as parser
    except ImportError as exc:
        raise ValueError("TOML editing requires Python 3.11 or later") from exc
    if any(not hasattr(parser, name) for name in ("parse_key", "parse_value", "skip_chars", "skip_comments_and_array_ws", "TOML_WS")):
        raise ValueError("this Python TOML parser is not supported for safe editing")
    if not isinstance(text, str) or not isinstance(path, tuple) or not path or any(not isinstance(x, str) for x in path):
        raise ValueError("invalid TOML edit")
    absent = value == AGY_ABSENT
    if not absent and not isinstance(value, bool):
        raise ValueError("Codex enabled must be a boolean")
    try:
        original = tomllib.loads(text)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"invalid TOML: {exc}") from exc
    expected = copy.deepcopy(original)
    current = expected
    for component in path[:-1]:
        if component not in current:
            if absent:
                return text
            current[component] = {}
        current = current[component]
        if not isinstance(current, dict):
            raise ValueError("TOML path is not a table: " + ".".join(path))
    if path[-1] in current and not isinstance(current[path[-1]], bool):
        raise ValueError("TOML enabled is not a boolean: " + ".".join(path))
    if absent:
        if path[-1] not in current:
            return text
        del current[path[-1]]
    else:
        if current.get(path[-1], AGY_ABSENT) == value:
            return text
        current[path[-1]] = value

    # tomllib normalizes CRLF internally.  Keep a mapping back to the original
    # source so a small edit never rewrites line endings or unrelated strings.
    chars, offsets, i = [], [0], 0
    while i < len(text):
        if text.startswith("\r\n", i):
            chars.append("\n"); i += 2
        else:
            chars.append(text[i]); i += 1
        offsets.append(i)
    src = "".join(chars)
    nodes, inline_tables, tables = {}, {}, []
    ws = parser.TOML_WS

    def skip_inline(pos):
        # Inline comments/newlines exist in newer TOML; the parser knows both.
        return parser.skip_comments_and_array_ws(src, pos)

    def scan_inline(pos, prefix):
        start = pos
        pos = skip_inline(pos + 1)
        pairs = []
        while pos < len(src) and src[pos] != "}":
            pair_start = pos
            key_end, key = parser.parse_key(src, pos)
            if src[key_end:key_end + 1] != "=":
                raise ValueError("unsupported inline TOML assignment")
            value_start = parser.skip_chars(src, key_end + 1, ws)
            value_end, parsed = parser.parse_value(src, value_start, float)
            full = prefix + key
            entry = {"value_start": value_start, "value_end": value_end, "pair_start": pair_start,
                     "pair_end": value_end, "inline": True, "parent": prefix}
            nodes[full] = entry
            if src[value_start:value_start + 1] == "{":
                scan_inline(value_start, full)
            pos = skip_inline(value_end)
            comma = pos if src[pos:pos + 1] == "," else None
            entry["comma_after"] = comma
            pairs.append(entry)
            if comma is None:
                break
            pos = skip_inline(comma + 1)
        if src[pos:pos + 1] != "}":
            raise ValueError("unsupported inline TOML table")
        for index, pair in enumerate(pairs):
            pair["previous_comma"] = pairs[index - 1]["comma_after"] if index else None
            pair["next_start"] = pairs[index + 1]["pair_start"] if index + 1 < len(pairs) else None
        inline_tables[prefix] = {"open": start, "close": pos, "pairs": pairs}

    pos, header, first_header = 0, (), len(src)
    while pos < len(src):
        pos = parser.skip_chars(src, pos, ws)
        if pos >= len(src):
            break
        if src[pos] == "\n":
            pos += 1; continue
        if src[pos] == "#":
            end = src.find("\n", pos)
            pos = len(src) if end < 0 else end + 1
            continue
        if src[pos] == "[":
            first_header = min(first_header, src.rfind("\n", 0, pos) + 1)
            array = src.startswith("[[", pos)
            end, header = parser.parse_key(src, parser.skip_chars(src, pos + (2 if array else 1), ws))
            suffix = "]]" if array else "]"
            if not src.startswith(suffix, end):
                raise ValueError("unsupported TOML table header")
            header_line = src.rfind("\n", 0, pos) + 1
            if tables:
                tables[-1]["end"] = header_line
            tables.append({"path": header, "end": len(src), "array": array})
            pos = end + len(suffix)
        else:
            pair_start = pos
            key_end, key = parser.parse_key(src, pos)
            if src[key_end:key_end + 1] != "=":
                raise ValueError("unsupported TOML assignment")
            value_start = parser.skip_chars(src, key_end + 1, ws)
            value_end, parsed = parser.parse_value(src, value_start, float)
            full = header + key
            nodes[full] = {"value_start": value_start, "value_end": value_end,
                           "pair_start": pair_start, "pair_end": value_end, "inline": False}
            if src[value_start:value_start + 1] == "{":
                scan_inline(value_start, full)
            pos = value_end
        pos = parser.skip_chars(src, pos, ws)
        if src[pos:pos + 1] == "#":
            end = src.find("\n", pos)
            pos = len(src) if end < 0 else end
        if pos < len(src) and src[pos] != "\n":
            raise ValueError("unsupported TOML layout")
        if pos < len(src):
            pos += 1

    node = nodes.get(path)
    newline = "\r\n" if "\r\n" in text else "\n"
    if node and not absent:
        start, end, replacement = node["value_start"], node["value_end"], str(value).lower()
    elif node:
        if node["inline"]:
            if node["next_start"] is not None:
                start, end = node["pair_start"], node["next_start"]
            elif node["previous_comma"] is not None:
                start, end = node["previous_comma"], node["pair_end"]
            else:
                start, end = node["pair_start"], node["pair_end"]
            if "#" in src[start:end]:
                raise ValueError("cannot remove commented inline TOML key safely")
        else:
            start = src.rfind("\n", 0, node["pair_start"]) + 1
            line_end = src.find("\n", node["value_end"])
            line_end = len(src) if line_end < 0 else line_end + 1
            if "#" in src[node["value_end"]:line_end]:
                raise ValueError("cannot remove commented TOML key safely")
            end = line_end
        replacement = ""
    else:
        inline = max((prefix for prefix in inline_tables if path[:len(prefix)] == prefix), key=len, default=None)
        if inline is not None:
            table = inline_tables[inline]
            start = end = table["pairs"][-1]["pair_end"] if table["pairs"] else table["open"] + 1
            key = ".".join(json.dumps(part, ensure_ascii=False) for part in path[len(inline):])
            replacement = (", " if table["pairs"] else "") + key + " = " + str(value).lower()
        else:
            candidates = [table for table in tables if not table["array"] and path[:len(table["path"])] == table["path"]]
            table = max(candidates, key=lambda item: len(item["path"]), default=None)
            prefix = table["path"] if table else ()
            start = end = table["end"] if table else first_header
            key = ".".join(json.dumps(part, ensure_ascii=False) for part in path[len(prefix):])
            replacement = (newline if start and src[start - 1] != "\n" else "") + key + " = " + str(value).lower() + newline
    result = text[:offsets[start]] + replacement + text[offsets[end]:]
    try:
        actual = tomllib.loads(result)
    except ValueError as exc:
        raise ValueError(f"unsupported TOML layout: {exc}") from exc
    if absent:
        # Removing a dotted key can also remove its implicit empty tables;
        # explicit user tables remain in the parsed result and are retained.
        for depth in range(len(path) - 2, -1, -1):
            expected_parent, actual_parent = expected, actual
            for component in path[:depth]:
                expected_parent = expected_parent.get(component, {}) if isinstance(expected_parent, dict) else {}
                actual_parent = actual_parent.get(component, {}) if isinstance(actual_parent, dict) else {}
            component = path[depth]
            if isinstance(expected_parent, dict) and expected_parent.get(component) == {} and (
                    not isinstance(actual_parent, dict) or component not in actual_parent):
                del expected_parent[component]
    if actual != expected:
        raise ValueError("TOML edit changed an unplanned value")
    return result


def _codex_byte_limit(config):
    v = config.get("project_doc_max_bytes")
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else 32768


def _codex_global_instructions():
    home = os.environ.get("CODEX_HOME") or os.path.join(HOME, ".codex")
    return _first_nonempty(os.path.join(home, "AGENTS.override.md"), os.path.join(home, "AGENTS.md"))


def _codex_instruction_names(config):
    fallback = config.get("project_doc_fallback_filenames")
    return ["AGENTS.override.md", "AGENTS.md"] + ([n for n in fallback if isinstance(n, str)] if isinstance(fallback, list) else [])


def _codex_project_dirs(project_dir):
    dirs = _dirs_from_root(project_dir)
    roots = [i for i, d in enumerate(dirs) if os.path.exists(os.path.join(d, ".git"))]
    return dirs[roots[-1]:] if roots else [os.path.abspath(project_dir)]


def _codex_instructions(project_dir):
    """Codex 0.166 측정 규칙. 전역은 비어 있지 않은 첫 파일. 프로젝트는 Git 루트부터 폴더마다 처음 발견한
    파일 하나이고, 비어 있으면 그 폴더 지침은 없다. 대체 이름은 그 뒤에 보고, 크기 한도는 프로젝트 쪽에만 든다."""
    out = _codex_global_instructions()
    config = _codex_config()
    names = _codex_instruction_names(config)
    budget = _codex_byte_limit(config)
    for d in _codex_project_dirs(project_dir):
        found = next((os.path.join(d, n) for n in names if os.path.isfile(os.path.join(d, n))), None)
        size = _file_size(found) if found else 0
        if budget > 0 and size > 0:
            out.append(found)
            budget -= size
    return out


def _codex_cut_texts(files, texts):
    """프로젝트 쪽 지침을 크기 한도에 맞춰 자른 본문과 잘렸는지. 넘치면 파일 중간에서 잘린다(측정)."""
    home = os.environ.get("CODEX_HOME") or os.path.join(HOME, ".codex")
    global_file = _first_nonempty(os.path.join(home, "AGENTS.override.md"), os.path.join(home, "AGENTS.md"))
    global_real = os.path.realpath(global_file[0]) if global_file else None
    budget = _codex_byte_limit(_codex_config())
    out, truncated = [], False
    for f in files:
        t = texts[f]
        if t is not None and f != global_real:
            raw = t.encode("utf-8")
            if len(raw) > budget:
                t, truncated = raw[:budget].decode("utf-8", "ignore"), True
            budget = max(0, budget - len(raw))
        out.append(t)
    return out, truncated


# 에이전트마다 세션을 시작할 때 늘 읽는 지침 파일. 하위 폴더의 파일은 그 폴더를 건드릴 때만
# 읽히므로 넣지 않는다. 출처: INSTRUCTION_SOURCES 의 도구 표와 각 도구 문서(ADR 11).
def session_instructions(project_dir, pending_claude_path=None):
    """-> {에이전트: [파일 경로]} (실재하는 것만, 링크는 대상으로, 중복 없이)"""
    P = lambda *a: os.path.join(project_dir, *a)
    plan = {
        "Claude Code": _claude_instructions(project_dir),
        "Codex": _codex_instructions(project_dir),
        "Cursor": [P("AGENTS.md")],
        "Copilot": [P(".github", "copilot-instructions.md"), P("AGENTS.md")],
        "Antigravity": _antigravity_instructions(project_dir),
    }
    excludes = claude_md_excludes(project_dir)
    user_scope = os.path.realpath(CLAUDE_DIR) + os.sep       # 사용자 지침의 가져오기는 승인이 필요 없다(공식 문서)
    inside = None if _external_imports_approved(project_dir) else os.path.realpath(project_dir) + os.sep
    out = {}
    for agent, paths in plan.items():
        seen = []
        for p in paths:
            for f in (_imports_of(p, excludes=excludes, inside=None if os.path.realpath(p).startswith(user_scope) else inside,
                                     pending=pending_claude_path)
                      if agent == "Claude Code" else ([os.path.realpath(p)] if os.path.isfile(p) else [])):
                if f not in seen:
                    seen.append(f)
        out[agent] = seen
    return out


INSTRUCTION_READ_MAX = 400_000


def session_load(project_dir, tk):
    """머리글용: 에이전트마다 세션 시작 때 읽히는 지침 수·스킬 수·토큰 합(지침 본문 + 스킬 이름·설명).
    어느 한쪽이라도 못 셌으면 tokens 는 None. 스킬 쪽 수는 _attach_tokens 가 센 tk 를 그대로 쓴다."""
    files = session_instructions(project_dir)
    texts = {}
    for paths in files.values():
        for f in paths:
            if f not in texts:
                try:
                    with open(f, encoding="utf-8", errors="replace") as fh:
                        texts[f] = fh.read(INSTRUCTION_READ_MAX)
                except OSError:
                    texts[f] = None
    codex_texts, codex_truncated = _codex_cut_texts(files["Codex"], texts)
    claude_texts = [_strip_block_html_comments(texts[f]) if texts[f] is not None else None for f in files["Claude Code"]]
    wanted = [t for t in list(texts.values()) + codex_texts + claude_texts if t is not None]
    state, counts = count_tokens(wanted) if wanted else ("ok", {})
    out = {}
    for agent in SKILL_AGENTS:
        sk = (tk.get("agents") or {}).get(agent) or {"skills": 0, "measured": 0, "tokens": 0}
        instr = {"Codex": codex_texts, "Claude Code": claude_texts}.get(agent) or [texts[f] for f in files[agent]]
        ok = tk.get("state") == "ok" and state == "ok" and sk["measured"] == sk["skills"] and all(t is not None and t in counts for t in instr)
        out[agent] = {"instructions": len(instr), "skills": sk["skills"],
                      "tokens": (sk["tokens"] or 0) + sum(counts[t] for t in instr) if ok else None}
        if agent == "Codex" and codex_truncated:
            out[agent]["truncated"] = True
    return out


_RELATED_RE = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)|`([^`\s]+\.(?:md|mdc|txt))`")
RELATED_EXTS = (".md", ".mdc", ".txt")
RELATED_MAX = 50
_related_cache = {}     # path -> (잰 시각, mtime, 결과). 이 패널은 3초마다 다시 그려진다.


def _related_docs(path, project_dir):
    """본문에 경로나 링크로만 적힌 문서. 필요할 때 읽히는 것이라 시작 합계에는 넣지 않는다.
    글자에서 찾은 추정이므로 실제로 있는 문서 파일만 남긴다. 코드 블록과 URL은 건너뛴다.
    지침은 남의 저장소에서 올 수 있으니 그 파일의 폴더와 프로젝트 안만 허용한다. 링크는 대상으로 판단한다."""
    try:
        mtime = os.stat(path).st_mtime
    except OSError:
        return []
    with _cache_lock:
        hit = _related_cache.get((path, project_dir))
    if hit and _cache_fresh(hit[0], SCAN_TTL, time.time(), stamp=mtime, expected=hit[1]):
        return hit[2]
    real = os.path.realpath(path)
    roots = (os.path.dirname(real) + os.sep, os.path.realpath(project_dir) + os.sep)
    found, fence = [], None
    try:
        with open(real, encoding="utf-8", errors="replace") as f:
            for line in f:
                if len(found) >= RELATED_MAX:
                    break
                m = _FENCE_RE.match(line)
                if fence or m:
                    if not fence:
                        fence = m.group(1)
                    elif m and m.group(1)[0] == fence[0] and not line[m.end():].strip():
                        fence = None
                    continue
                for link, code in _RELATED_RE.findall(line):
                    raw = (link or code).split("#")[0]
                    if not raw or "://" in raw or raw.startswith("mailto:"):
                        continue
                    t = os.path.expanduser(raw)
                    t = t if os.path.isabs(t) else os.path.normpath(os.path.join(os.path.dirname(real), t))
                    if len(found) >= RELATED_MAX or not t.endswith(RELATED_EXTS) or t in found:
                        continue
                    target = os.path.realpath(t)
                    if target != real and target.startswith(roots) and os.path.isfile(target):
                        found.append(t)
    except OSError:
        return []
    with _cache_lock:
        _related_cache[(path, project_dir)] = (time.time(), mtime, found)
    return found


def _file_row(label, path, tool="Claude Code"):
    exists = os.path.isfile(path)
    st = os.stat(path) if exists else None
    if exists:
        READABLE_PATHS.add(path)
    return {
        "name": label,
        "exists": exists,
        "size": st.st_size if st else 0,
        "mtime": int(st.st_mtime) if st else 0,
        "path": path,
        "tool": tool,
        "link": _link_info(path),
    }


SKIP_DIRS = {"node_modules", "venv", ".venv", "dist", "build", "target", "vendor",
             "__pycache__", ".git", "Pods", ".next", ".nuxt", ".cache", "coverage"}

# 프로젝트 하나를 훑는 비용의 상한. 이 패널은 3초마다 다시 그려지므로 큰 저장소에서
# 디스크를 계속 긁고 있으면 안 된다. 넘으면 멈추고 잘렸다는 사실을 화면에 밝힌다.
SCAN_DIR_BUDGET = 4000
SCAN_ROW_CAP = 300
SCAN_TTL = 20.0
_scan_cache = {}  # project_dir -> (잰 시각, (행, 잘림))

# 지침은 루트에만 있지 않다. Claude Code는 하위 디렉터리의 CLAUDE.md를 읽고,
# 모노레포는 패키지마다 따로 둔다. 그래서 밑까지 내려간다.
_FLAT_NAMES = {"CLAUDE.md": "Claude Code"}
_NESTED_FLAT = []
for _rel, _tool in INSTRUCTION_SOURCES:
    if _rel.endswith("/"):
        continue
    (_NESTED_FLAT.append((_rel, _tool)) if "/" in _rel else _FLAT_NAMES.setdefault(_rel, _tool))
_DIR_SOURCES = [(r, t) for r, t in INSTRUCTION_SOURCES if r.endswith("/")]


PROJECT_MARKERS = [
    os.path.join(".claude", "skills"), os.path.join(".claude", "agents"),
    os.path.join(".claude", "settings.json"), os.path.join(".claude", "settings.local.json"),
    os.path.join(".agents", "skills"), os.path.join(".cursor", "skills"),
    os.path.join(".codex", "skills"), os.path.join(".github", "skills"),
]


def _scan_tree(project_dir):
    """project_dir 아래 전체에서 지침 파일과 하위 프로젝트를 찾는다.
    -> (행 목록, 잘렸는지, 하위 프로젝트 경로)"""
    rows, dirs, truncated, subprojects = [], 0, False, []
    for cur, subs, files in os.walk(project_dir):
        dirs += 1
        if dirs > SCAN_DIR_BUDGET or len(rows) > SCAN_ROW_CAP:
            truncated = True
            break
        subs[:] = sorted(d for d in subs if not d.startswith(".") and d not in SKIP_DIRS)
        rel_dir = os.path.relpath(cur, project_dir)
        prefix = "" if rel_dir == "." else rel_dir.replace(os.sep, "/") + "/"
        for fn in sorted(files):
            tool = _FLAT_NAMES.get(fn)
            if tool:
                rows.append(_file_row(prefix + fn, os.path.join(cur, fn), tool))
        for rel, tool in _NESTED_FLAT:          # .github/copilot-instructions.md 처럼 경로가 붙은 것
            path = os.path.join(cur, rel.replace("/", os.sep))
            if os.path.isfile(path):
                rows.append(_file_row(prefix + rel, path, tool))
        if cur != project_dir and any(os.path.exists(os.path.join(cur, mk)) for mk in PROJECT_MARKERS):
            subprojects.append(cur)             # 자기 .claude/ 를 가진 폴더 = 별개 프로젝트
        for rel, tool in _DIR_SOURCES:          # .cursor/rules/ 같은 디렉터리형 (점 폴더라 위 가지치기에 걸린다)
            d = os.path.join(cur, rel.replace("/", os.sep).rstrip(os.sep))
            if not os.path.isdir(d):
                continue
            for fn in sorted(os.listdir(d)):
                if fn.endswith(RULE_EXTS):
                    rows.append(_file_row(prefix + rel + fn, os.path.join(d, fn), tool))
    return rows, truncated, subprojects


def _instruction_rows(project_dir):
    """전체 트리를 훑되 결과는 잠깐 재사용한다 (폴링이 3초라 매번 훑을 이유가 없다)."""
    now = time.time()
    with _cache_lock:
        hit = _scan_cache.get(project_dir)
    if hit and _cache_fresh(hit[0], SCAN_TTL, now):
        return hit[1]
    rows, truncated, subprojects = _scan_tree(project_dir)
    rows = [r for r in rows if r["name"] != "CLAUDE.md"]  # 루트 것은 위쪽 고정 행이 보여준다
    for sub in subprojects:
        remember_project(sub)                   # 목록에 올려두면 골라서 볼 수 있다
    with _cache_lock:
        _scan_cache[project_dir] = (now, (rows, truncated))
    return rows, truncated


# 스킬은 SKILL.md 형식이 공개 표준(agentskills.io)이라 폴더째 이식된다. 그런데 명세는
# **탐색 경로를 정하지 않아서**, 어디에 두느냐가 곧 어느 에이전트가 보느냐가 된다.
# Claude Code만 `.agents/skills`를 읽지 않는다는 게 이 표의 요점이다.
# 출처(2026-09 공식 문서): code.claude.com/docs/en/skills,
# learn.chatgpt.com/docs/build-skills, cursor.com/docs/context/skills,
# code.visualstudio.com/docs/copilot/customization/agent-skills, geminicli.com/docs/cli/skills
# Antigravity(agy)는 CLI에 들어 있는 문서와 2026-09 센티널 실측으로 확인했다(ADR 10).
SKILL_AGENTS = ["Claude Code", "Codex", "Cursor", "Copilot", "Antigravity"]

SKILL_ROOTS_PROJECT = [
    (".claude/skills", ["Claude Code", "Cursor", "Copilot"]),
    (".agents/skills", ["Codex", "Cursor", "Copilot", "Antigravity"]),
    (".cursor/skills", ["Cursor"]),
    (".codex/skills", ["Cursor", "Codex"]),     # Codex는 공식 문서에 없지만 0.166에서 측정했다
    (".github/skills", ["Copilot"]),
]

SKILL_ROOTS_HOME = [
    (".claude/skills", ["Claude Code", "Cursor", "Copilot"]),
    (".agents/skills", ["Codex", "Cursor", "Copilot", "Antigravity"]),  # agy 1.5.32가 읽는 것을 실측했다
    (".cursor/skills", ["Cursor"]),
    (".codex/skills", ["Cursor"]),
    (".copilot/skills", ["Copilot"]),
    (".gemini/config/skills", ["Antigravity"]),
    (".gemini/antigravity-cli/skills", ["Antigravity"]),  # agy CLI 전역(Antigravity 공식 문서)
]


def _same_bytes(a, b):
    try:
        with open(a, "rb") as fa, open(b, "rb") as fb:
            return fa.read() == fb.read()
    except OSError:
        return False


def _same_skill_file(a, b):
    return os.path.realpath(a) == os.path.realpath(b) or _same_bytes(a, b)


def _codex_hides(skill_md):
    """Codex 0.166 측정: agents/openai.yaml의 allow_implicit_invocation: false면 스킬 목록에 없다."""
    try:
        with open(os.path.join(os.path.dirname(skill_md), "agents", "openai.yaml"), encoding="utf-8") as f:
            return bool(re.search(r"^\s*allow_implicit_invocation:\s*false\b", f.read(), re.M))
    except (OSError, ValueError):
        return False


def _codex_project_trust(project_dir, user):
    """Use checkout trust first, then the main repository's trust."""
    repo = git_repository(project_dir) if project_dir else None
    roots = [repo["root"] if repo else os.path.realpath(project_dir)] if project_dir else []
    if repo:
        roots.append(os.path.dirname(repo["common_dir"]))
    projects = user.get("projects", {}) if isinstance(user, dict) else {}
    for root in dict.fromkeys(roots):
        entry = projects.get(root, {}) if isinstance(projects, dict) else {}
        level = entry.get("trust_level") if isinstance(entry, dict) else None
        if level in ("trusted", "untrusted"):
            return level
    return "unknown"


def _codex_project_bundled_disabled(project_dir):
    """Count project bundled=false only when Codex trusts this checkout."""
    if not project_dir or not os.path.isfile(os.path.join(project_dir, ".codex", "config.toml")):
        return False
    try:
        import tomllib
        text = _regular_file_text(_project_file_path(project_dir, ".codex/config.toml"))
        config = tomllib.loads(text or "")
        if config.get("skills", {}).get("bundled", {}).get("enabled") is not False:
            return False
        user = _codex_config()
        return _codex_project_trust(project_dir, user) == "trusted"
    except (OSError, ValueError, TypeError, AttributeError):
        return False


def _scan_codex_bundled(found, project_dir=None):
    """Codex가 스킬 폴더 밖에서 읽는 내장 스킬과 플러그인 스킬. 플러그인은 버전 폴더 중 가장 최근 것만 본다."""
    home = os.environ.get("CODEX_HOME") or os.path.join(HOME, ".codex")
    if not _codex_project_bundled_disabled(project_dir):
        _scan_skill_root(os.path.join(home, "skills", ".system"), "Codex built-in", ["Codex"], found, "")
    cache = os.path.join(home, "plugins", "cache")
    settings = _codex_config().get("plugins")
    settings = settings if isinstance(settings, dict) else {}
    try:
        import tomllib
        user = _codex_config()
        trusted = _codex_project_trust(project_dir, user) == "trusted"
        text = _regular_file_text(_project_file_path(project_dir, ".codex/config.toml")) if trusted else None
        overrides = tomllib.loads(text or "").get("plugins", {})
        if isinstance(overrides, dict):
            settings = copy.deepcopy(settings)
            for name, value in overrides.items():
                if isinstance(value, dict) and isinstance(value.get("enabled"), bool):
                    settings[name] = {**(settings.get(name) if isinstance(settings.get(name), dict) else {}),
                                      "enabled": value["enabled"]}
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    for market in sorted(os.listdir(cache)) if os.path.isdir(cache) else []:
        plugins = os.path.join(cache, market)
        for plugin in sorted(os.listdir(plugins)) if os.path.isdir(plugins) else []:
            base = os.path.join(plugins, plugin)
            state = settings.get(f"{plugin}@{market}")
            # 원격 설치 플러그인은 설정의 enabled = false로 꺼지지 않는다(0.166 실측)
            if isinstance(state, dict) and state.get("enabled") is False and \
                    not os.path.exists(os.path.join(base, ".codex-remote-plugin-install.json")):
                continue
            versions = [os.path.join(base, v) for v in os.listdir(base) if os.path.isdir(os.path.join(base, v))] if os.path.isdir(base) else []
            if versions:
                _scan_skill_root(os.path.join(max(versions, key=os.path.getmtime), "skills"),
                                 f"Codex plugin {plugin}", ["Codex"], found, plugin + ":")


def _outside_workdir(folder, workdir):
    """folder 가 작업 폴더 밖을 가리키는지. agy 1.5.32 는 프로젝트 .agents/skills 의 링크가 작업 폴더 밖이면
    --add-dir 가 그 대상을 품을 때만 읽는다(agy acp 실측, 대화형 화면은 미확인)."""
    base = os.path.realpath(workdir)
    return os.path.commonpath([os.path.realpath(folder), base]) != base


def _scan_skill_root(root, label, agents, found, prefix=None, workdir=None, agy_exclude=()):
    """링크거나 내용이 똑같은 스킬만 한 행으로 합친다. 내용이 다르면 행을 나누고, 에이전트는 먼저 찾은
    쪽에 둔다. Claude Code만 전역이 프로젝트를 이긴다(공식 문서). Codex는 내용이 다르면 모두 읽는다(0.166 실측).
    prefix를 주면 Codex 내장·플러그인 스킬로 보고, 선언한 이름에 prefix를 붙이며 목록에 안 나오는 것은 뺀다."""
    if not os.path.isdir(root):
        return
    root_agents = agents
    for name in sorted(os.listdir(root)):
        md = os.path.join(root, name, "SKILL.md")
        if not local_path(md) or not os.path.isfile(md):
            continue
        if prefix is not None:
            if _codex_hides(md):
                continue
            name = prefix + _frontmatter(md)[0]
        real = os.path.realpath(md)
        # 3초마다 도는 코드라 이름이 겹칠 때만 찾고 읽는다
        same_name = [r for r in found.values() if r["name"] == name] if name in found else []
        row = next((r for r in same_name if r["real"] == real or _same_bytes(r["path"], md)), None)
        if row is None:
            row = found[f"{name}@{label}" if same_name else name] = {
                "name": name, "agents": [], "roots": [], "path": md, "real": real, "codex_paths": set(), "codex_discovered": set()}
        row["roots"].append(label)
        agents = list(root_agents)
        if "Antigravity" in agents and agy_exclude:
            runtime_name = _frontmatter(md)[0]
            discovered = os.path.abspath(os.path.dirname(md))
            if any(("/" not in rule and runtime_name == rule) or
                   ("/" in rule and _agy_path_rule_matches(discovered, rule)) for rule in agy_exclude):
                agents.remove("Antigravity")
        if workdir and "Antigravity" in agents and (
                _outside_workdir(os.path.join(root, name), workdir) or _outside_workdir(md, workdir)):
            agents.remove("Antigravity")
        if "Codex" in agents:   # 내용이 같아 합친 행의 path는 다른 에이전트의 복사본일 수 있다
            row["codex_paths"] |= {md, real}
            row["codex_discovered"].add(md)
        others = [r for r in same_name if r is not row]
        for a in agents:
            taken = [r for r in others if a in r["agents"]] if a != "Codex" else []
            if a == "Claude Code" and taken and label.startswith("~/"):
                for r in taken:
                    r["agents"].remove(a)
                taken = []
            if not taken and a not in row["agents"]:
                row["agents"].append(a)
            if a == "Claude Code" and not taken and ("claude_path" not in row or label.startswith("~/")):
                row["claude_path"] = md
        READABLE_PATHS.add(md)


# 그룹의 스킬을 프로젝트에 심볼릭 링크해서 켜고 끈다. 도구별 설정 형식이 전부 다르지만
# (Claude Code만 프로젝트 단위 스위치가 있다) **폴더를 훑는
# 것은 모두 똑같이 하므로**, 폴더에 있냐 없냐가 유일한 도구 공통 스위치다.
# 링크를 따라가는 것은 Claude Code·Codex·Copilot에서 실측 확인했다(ADR 10).
# 이 둘이면 그 네 도구가 전부 켜진다. Cursor는 .claude/.agents 둘 다 읽는다.
GROUP_LINK_DIRS = [".claude/skills", ".agents/skills"]
GROUP_SKILL_SOURCE = ".agent-hud/skills"
LINK_DIRS_FILE = os.path.join(TOOL_DIR, "link-dirs.json")   # {프로젝트: [관리할 폴더]}
NO_CLAUDE_SEEN = "__no_claude_seen__"   # 그 파일에서 ~/.claude 없이 본 프로젝트 목록. 나중에 설치했는지 가른다
_link_dirs_lock = threading.Lock()      # 화면 폴링도 이 파일에 쓰므로 읽기부터 쓰기까지 한 번에 한다


def link_dirs(project_dir):
    """이 프로젝트에서 스킬을 공유할 폴더. 고른 값이 없으면 ~/.claude가 있을 때만 .claude/skills를 넣는다.
    사용 여부를 확정할 수 없는 신호라 기본값으로만 쓴다. 프로젝트에 커밋된 .claude/는 동의로 보지 않는다."""
    saved = read_json(LINK_DIRS_FILE, {}).get(project_dir)
    if isinstance(saved, list) and saved and all(d in GROUP_LINK_DIRS for d in saved):
        return [d for d in GROUP_LINK_DIRS if d in saved]
    return list(GROUP_LINK_DIRS) if os.path.isdir(os.path.join(HOME, ".claude")) else [".agents/skills"]


def set_link_dirs(project_dir, dirs):
    if not isinstance(dirs, list) or not dirs or any(d not in GROUP_LINK_DIRS for d in dirs):
        return False, "choose supported skill directories"
    try:
        with _link_dirs_lock:
            data = read_json(LINK_DIRS_FILE, {})
            data[project_dir] = [d for d in GROUP_LINK_DIRS if d in dirs]
            if project_dir in data.get(NO_CLAUDE_SEEN, []):
                data[NO_CLAUDE_SEEN].remove(project_dir)
            write_json(LINK_DIRS_FILE, data, ensure_ascii=False, indent=2)
    except Exception as e:
        return False, str(e)
    return True, ""


# 플러그인은 스킬만 담지 않는다. 공식 문서 기준 구성 요소와, 그중 무엇이 다른 에이전트로
# 갈 수 있는지. 체크박스는 스킬만 옮기므로 나머지가 있으면 화면이 그 사실을 말해야 한다.
# 출처: code.claude.com/docs/en/plugins (Plugin structure overview)
PLUGIN_PARTS = [
    # (경로, 이름, 다른 에이전트로 가나)
    ("agents", "agents", True),          # Cursor·Copilot이 .claude/agents를 읽는다
    (".mcp.json", "mcp", True),          # MCP는 공통 규격, 설정 위치만 다르다
    ("commands", "commands", False),
    ("hooks", "hooks", False),
    (".lsp.json", "lsp", False),
    ("monitors", "monitors", False),
    ("bin", "bin", False),
    ("settings.json", "settings", False),
]


def plugin_components(install_path):
    """스킬 말고 이 플러그인에 또 뭐가 들어 있나. 개수까지 센다 -- '커맨드'만 있으면
    하나인지 스무 개인지 알 수 없다."""
    if not install_path:
        return []
    out = []
    for rel, name, portable in PLUGIN_PARTS:
        path = os.path.join(install_path, rel)
        if not os.path.exists(path):
            continue
        if os.path.isdir(path):
            n = sum(1 for f in os.listdir(path) if not f.startswith("."))
        else:
            n = 1          # .mcp.json 처럼 파일 하나로 된 것
        if n:
            out.append({"name": name, "portable": portable, "n": n})
    return out


def plugin_skills():
    """설치된 플러그인 -> {스킬 이름: 폴더 경로}. Claude Code가 실제로 싣는 스킬만이다."""
    return _loaded_plugin_skills()


def _link_path(project_dir, rel, skill):
    return os.path.join(project_dir, rel.replace("/", os.sep), skill)


def _skill_source_folders(root, *, include_links=True):
    if os.path.isdir(root):
        for name in sorted(os.listdir(root)):
            folder = os.path.join(root, name)
            if (include_links or not os.path.islink(folder)) and os.path.isfile(os.path.join(folder, "SKILL.md")):
                yield name, folder


def _user_skill_sources():
    for rel, _ in SKILL_ROOTS_HOME:
        yield from _skill_source_folders(os.path.join(HOME, rel))


def _project_skill_sources():
    roots = [rel for rel, _ in SKILL_ROOTS_PROJECT] + [GROUP_SKILL_SOURCE]
    for project in known_projects():
        for rel in roots:
            root = os.path.join(project, rel)
            if rel == GROUP_SKILL_SOURCE and local_path(root) != os.path.join(local_path(project) or "", rel):
                continue
            for name, folder in _skill_source_folders(root, include_links=False):
                yield name, folder, project


def project_skills():
    """등록된 프로젝트 중 이름별 첫 스킬 원본 -> {이름: (폴더, 프로젝트)}."""
    out = {}
    for name, folder, project in _project_skill_sources():
        out.setdefault(name, (folder, project))
    return out


def skill_sources(project_dir):
    """{스킬 이름: 원본 폴더}. 플러그인이 우선이며, 그 뒤 사용자와 프로젝트 원본을 본다."""
    out = {}
    for skills in plugin_skills().values():
        out.update(skills)
    for name, folder in _user_skill_sources():
        out.setdefault(name, folder)
    for name, (folder, _) in project_skills().items():
        out.setdefault(name, folder)
    return out


def skill_candidates():
    """{스킬 이름: [원본 폴더]}. 내용이 다른 동명 원본을 모두 둔다."""
    found = [item for skills in plugin_skills().values() for item in skills.items()]
    found.extend(_user_skill_sources())
    found.extend((name, folder) for name, folder, _ in _project_skill_sources())
    out = {}
    for name, folder in found:
        dirs = out.setdefault(name, [])
        if not any(_same_skill_file(os.path.join(d, "SKILL.md"), os.path.join(folder, "SKILL.md")) for d in dirs):
            dirs.append(folder)
    return out


def _plugin_skill_paths():
    return {local_path(path) for skills in plugin_skills().values() for path in skills.values()}


def _share_dirs(project_dir, src):
    """공유 체크박스가 링크할 폴더. 플러그인 스킬은 Claude Code가 이미 플러그인으로 읽을 수 있고, .claude/skills에
    걸면 꺼 둔 플러그인의 스킬이 켜지므로 다른 에이전트의 폴더에만 건다."""
    dirs = link_dirs(project_dir)
    plugin_paths = _plugin_skill_paths()
    if local_path(src) in plugin_paths:
        return [d for d in dirs if d != ".claude/skills"]
    return dirs


def _missing_in_claude(project_dir):
    """.agents/skills에 있는데 .claude/skills에 없는 스킬 -> {이름: 원본}. 플러그인 스킬은 플러그인으로 읽을 수 있어 뺀다."""
    root = os.path.join(project_dir, ".agents", "skills")
    plugin_paths = _plugin_skill_paths()
    out = {}
    for name in sorted(os.listdir(root)) if os.path.isdir(root) else []:
        src = local_path(os.path.join(root, name))
        if src not in plugin_paths and _skill_file_readable(src) and \
                _skill_path_state(project_dir, ".claude/skills", name, src) in ("missing", "broken"):
            out[name] = src
    return out


def claude_connect_state(project_dir):
    """Claude Code 없이 쓰던 프로젝트에 그 뒤 Claude Code가 생겼으면 연결할 것 -> {"names", "group"}, 아니면 None."""
    data = read_json(LINK_DIRS_FILE, {})
    if project_dir in data:
        return None
    seen = data.get(NO_CLAUDE_SEEN, [])
    if not os.path.isdir(os.path.join(HOME, ".claude")):
        if project_dir not in seen:
            _mark_no_claude_seen(project_dir, True)
        return None
    if project_dir not in seen:
        return None
    names = sorted(_missing_in_claude(project_dir))
    group = read_json(SETS_FILE, {}).get(project_dir, "")
    if not names and not group:     # 할 일이 없으면 전환이 끝난 것이다
        _mark_no_claude_seen(project_dir, False)
        return None
    return {"names": names, "group": group}


def _mark_no_claude_seen(project_dir, seen):
    try:
        with _link_dirs_lock:
            data = read_json(LINK_DIRS_FILE, {})
            rest = [p for p in data.get(NO_CLAUDE_SEEN, []) if p != project_dir]
            data[NO_CLAUDE_SEEN] = rest + [project_dir] if seen else rest
            write_json(LINK_DIRS_FILE, data, ensure_ascii=False, indent=2)
    except OSError as e:
        print(f"could not save {LINK_DIRS_FILE}: {e}", file=sys.stderr)


def connect_claude(project_dir, keep=False):
    """사용자가 고른 대로 처리한다. keep이면 지금 폴더를 고른 값으로 기록해 다시 묻지 않는다."""
    if keep:
        return set_link_dirs(project_dir, [".agents/skills"])
    state = claude_connect_state(project_dir)
    if state is None:
        return True, ""
    errors = []
    if state["group"]:
        ok, err = assign_set(state["group"], project_dir)
        if not ok:
            errors.append(err)
    for name, src in _missing_in_claude(project_dir).items():
        ok, err = link_skill(name, True, project_dir, src=src, dirs=[".claude/skills"])
        if not ok:
            errors.append(f"{name}: {err}")
    if errors:
        return False, "; ".join(errors)[:300]
    _mark_no_claude_seen(project_dir, False)
    return True, ""


def skill_is_shared(project_dir, name, src=None):
    """이 프로젝트가 관리하는 스킬 폴더 모두에서 그 스킬이 보이나. 링크가 걸려 있거나, 그 자리가 원본
    자체면 된다(원본이 이 프로젝트 안에 있는 경우)."""
    src = src or skill_sources(project_dir).get(name)
    if not _valid_skill_name(name):
        return False
    return bool(src) and all(_skill_path_state(project_dir, d, name, src) in ("linked", "original")
                            for d in _share_dirs(project_dir, src))


def link_skill(name, on, project_dir, src=None, also=(), dirs=None):
    """스킬 하나를 이 프로젝트의 관리 폴더로 열거나, 모든 폴더에서 닫는다.
    원본이 어디에 있든(플러그인·~/.claude·~/.agents) 비어 있는 폴더만 채운다 --
    그래서 방향(claude->agents, agents->claude)을 따질 필요가 없다.
    src는 그룹이 고른 원본. also는 끌 때 함께 지워도 되는, 다른 그룹이 건 원본들. dirs는 켤 때 링크할 폴더."""
    if not project_dir or not os.path.isdir(project_dir):
        return False, "project not found"
    if not _valid_skill_name(name):
        return False, "invalid skill name"
    src = src or skill_sources(project_dir).get(name)
    if not src:
        return False, "unknown skill"
    managed = _share_dirs(project_dir, src) if dirs is None else dirs
    try:
        for rel in GROUP_LINK_DIRS:
            dst = _link_path(project_dir, rel, name)
            state = _skill_path_state(project_dir, rel, name, src)
            if rel not in managed and (on or state == "blocked"):
                continue
            if state == "blocked":
                return False, "skill directory is linked or inaccessible"
            if on:
                if state in ("linked", "original", "occupied"):
                    continue  # 진짜 폴더는 사용자 것이다. 건드리지 않는다.
                if state != "missing":
                    return False, "existing link has a different or unavailable source"
                result = _create_skill_link(project_dir, rel, name, src)
                if result not in ("created", "linked", "original"):
                    return False, "skill link could not be created: " + result
            elif os.path.islink(dst):
                if local_path(dst) not in {local_path(p) for p in (src, *also)}:
                    return False, "existing link has a different source"
                os.unlink(dst)  # 링크만 지운다
    except Exception as e:
        return False, str(e)
    return True, ""


def _share_selected_skill(project_dir, name, expected_source):
    """Validate the source and destination the user saw before writing links."""
    if not _valid_skill_name(name) or not isinstance(expected_source, str):
        return False, "invalid skill source"
    try:
        with _group_transaction():
            source = local_path(skill_sources(project_dir).get(name))
            if source != expected_source or not _skill_file_readable(source):
                return False, "skill source changed; review the current source"
            dirs = _share_dirs(project_dir, source)
            if not dirs or any(_skill_path_state(project_dir, rel, name, source) not in
                               ("missing", "linked", "original") for rel in dirs):
                return False, "skill destination changed or is unavailable"
            return link_skill(name, True, project_dir, src=source, dirs=dirs)
    except OSError as e:
        return False, str(e)


# Local HUD data, never written into a checkout or an agent's settings.
WORKTREE_FILE = os.path.join(TOOL_DIR, "worktree-skills.json")
_worktree_lock = threading.RLock()
WORKTREE_POLL_SECONDS = 15


@contextmanager
def _worktree_transaction():
    # The setup CLI and server are separate processes; a thread lock alone can
    # lose an exclusion or a newly saved default during automatic application.
    with _worktree_lock:
        with open(WORKTREE_FILE + ".lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)


def local_path(path):
    return activity_module().local_path(path)


def _git_read(path, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_OPTIONAL_LOCKS"] = "0"
    try:
        p = subprocess.run(["git", "-C", path, *args], env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=3)
        return os.fsdecode(p.stdout) if p.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def git_repository(path):
    path = local_path(path)
    if not path or not os.path.isdir(path):
        return None
    top = _git_read(path, "rev-parse", "--show-toplevel")
    common = _git_read(path, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if top is None or common is None:
        return None
    top, common = local_path(top.removesuffix("\n")), local_path(common.removesuffix("\n"))
    return {"root": top, "common_dir": common} if top and common else None


def _worktree_repository(path):
    """Read ordinary Git metadata; defer unusual or unreadable layouts to Git."""
    if not path or not os.path.isdir(path):
        return None
    try:
        dot = os.path.join(path, '.git')
        from hud_activity.adapters import _small as small
        if os.path.isdir(dot):
            gitdir = local_path(dot)
        else:
            entry = small(dot)
            if not entry.startswith('gitdir: '):
                return git_repository(path)
            gitdir = local_path(os.path.join(path, entry[8:]))
        if not gitdir or not os.path.isdir(gitdir):
            return git_repository(path)
        head = small(os.path.join(gitdir, 'HEAD'))
        if not (re.fullmatch(r'ref: refs/[^\s]+', head) or re.fullmatch(r'[0-9a-fA-F]{40}|[0-9a-fA-F]{64}', head)):
            return git_repository(path)
        common_file = os.path.join(gitdir, 'commondir')
        common = local_path(os.path.join(gitdir, small(common_file))) if os.path.isfile(common_file) else gitdir
        if not common or not os.path.isdir(os.path.join(common, 'objects')) or not os.path.isdir(os.path.join(common, 'refs')):
            return git_repository(path)
        # Config includes or an explicit worktree can change Git's root resolution.
        for config in (os.path.join(common, 'config'), os.path.join(gitdir, 'config.worktree')):
            if os.path.exists(config):
                with open(config, encoding='utf-8') as f:
                    text = f.read(65537)
                if len(text) > 65536 or re.search(r'(?im)^\s*(?:\[include(?:if)?\b|worktree\s*=)', text):
                    return git_repository(path)
        return {'root': path, 'common_dir': common}
    except (OSError, UnicodeError, ValueError):
        return git_repository(path)


def git_worktrees(repo):
    raw = _git_read(repo["root"], "worktree", "list", "--porcelain", "-z")
    if raw is None:
        return None  # distinguish an unavailable Git query from an empty list
    rows, row = [], {}
    for field in raw.split("\0"):
        if not field:
            if row:
                path = local_path(row["path"])
                actual = _worktree_repository(path) if path and not row.get("prunable") else None
                row["available"] = bool(actual and actual["root"] == path and
                                        actual["common_dir"] == repo["common_dir"] and not row.get("prunable"))
                row["path"] = path or row["path"]
                rows.append(row)
                row = {}
        elif field.startswith("worktree "):
            row = {"path": field[9:], "branch": "", "detached": False}
        elif field.startswith("branch "):
            row["branch"] = field[7:].removeprefix("refs/heads/")
        elif field == "detached":
            row["detached"] = True
        elif field.startswith("prunable") or field == "bare":
            row["prunable"] = True
    return rows


def _valid_skill_name(name):
    return isinstance(name, str) and bool(name) and name not in (".", "..") and not any(
        c in name for c in ("/", "\\", "\0"))


def _skill_file_readable(source):
    if not source:
        return False
    md = local_path(os.path.join(source, "SKILL.md"))
    if not md or not os.path.isfile(md):
        return False
    try:
        with open(md, "rb") as file:
            file.read(1)
        return True
    except OSError:
        return False


def _skill_dir(project, rel):
    """.agents/skills -> ../.claude/skills처럼 체크아웃 안의 다른 스킬 폴더를 가리키는 링크면 그 폴더.
    두 이름이 한 폴더이므로 그쪽 기준으로 보고 쓴다. 그 밖의 링크는 그대로 돌려줘 막히게 둔다."""
    real, root = local_path(os.path.join(project, rel)), local_path(project)
    for d in GROUP_LINK_DIRS:
        if root and real == os.path.join(root, d.replace("/", os.sep)):
            return d
    return rel


def _skill_path_state(project, rel, name, source):
    rel = _skill_dir(project, rel)
    # A linked parent directory must never become a write-through to another checkout.
    cur = project
    for part in rel.split("/"):
        cur = os.path.join(cur, part)
        if os.path.islink(cur) or (os.path.lexists(cur) and not os.path.isdir(cur)):
            return "blocked"
    dst = os.path.join(cur, name)
    real_src = local_path(source)
    if not _skill_file_readable(real_src):
        return "source_missing"
    if os.path.islink(dst):
        real = local_path(dst)
        if real is None:
            return "blocked"
        if not _skill_file_readable(real):
            return "broken"
        return "linked" if real == real_src else "conflict"
    if os.path.lexists(dst):
        return "original" if local_path(dst) == real_src else "occupied"
    return "missing"


def _validated_worktree_config(project, config, trusted=False):
    if not isinstance(config, dict):
        raise ValueError("invalid skill configuration")
    dirs, skills = config.get("dirs"), config.get("skills")
    if not isinstance(dirs, list) or not dirs or any(d not in GROUP_LINK_DIRS for d in dirs):
        raise ValueError("choose supported skill directories")
    if not isinstance(skills, list) or not skills:
        raise ValueError("choose at least one skill")
    sources = skill_sources(project) if not trusted else {}
    out, seen = [], set()
    for item in skills:
        if not isinstance(item, dict) or not _valid_skill_name(item.get("name")):
            raise ValueError("invalid skill name")
        name, source = item["name"], local_path(item.get("source"))
        if name in seen:
            raise ValueError("duplicate skill name")
        seen.add(name)
        if not _skill_file_readable(source):
            raise ValueError("skill source is unavailable: " + name)
        if not trusted and source != local_path(sources.get(name)):
            # Preserve the actual source of a shared project skill even when a
            # same-named plugin or user skill wins the general source index.
            existing = [local_path(_link_path(project, d, name)) for d in GROUP_LINK_DIRS]
            if source not in existing:
                raise ValueError("unknown skill source: " + name)
        out.append({"name": name, "source": source})
    return {"skills": out, "dirs": list(dict.fromkeys(dirs))}


def _worktree_plan(project, targets, config, trusted=False, repo=None, worktrees=None, available=None):
    project = local_path(project)
    if repo is None:
        repo = git_repository(project)
    if not repo or project != repo["root"]:
        raise ValueError("select a repository checkout root")
    config = _validated_worktree_config(project, config, trusted)
    if worktrees is None:
        worktrees = git_worktrees(repo)
    if worktrees is None:
        raise ValueError("could not read worktree list")
    if available is None:
        available = {r["path"] for r in worktrees if r["available"]}
    if not isinstance(targets, list) or not targets:
        raise ValueError("choose a worktree")
    targets = [local_path(t) for t in targets]
    if any(t not in available for t in targets):
        raise ValueError("worktree is unavailable or belongs to a different repository")
    rows = [{"project": target, "dir": rel, "name": sk["name"], "source": sk["source"],
             "state": _skill_path_state(target, rel, sk["name"], sk["source"])}
            for target in dict.fromkeys(targets) for rel in config["dirs"] for sk in config["skills"]]
    return repo, config, rows


def preview_worktree_skills(project, targets, config):
    try:
        _, _, rows = _worktree_plan(project, targets, config)
        return {"ok": True, "rows": rows}
    except (ValueError, OSError) as e:
        return {"ok": False, "error": str(e), "rows": []}


def _fill_skill_link(row, repo):
    """Create one absent entry through directory FDs; never unlink an existing entry."""
    target = row["project"]
    state = _skill_path_state(target, row["dir"], row["name"], row["source"])
    if state != "missing":
        return state
    actual = git_repository(target)
    if not actual or actual != {"root": target, "common_dir": repo["common_dir"]}:
        return "unavailable"
    return _create_skill_link(target, row["dir"], row["name"], row["source"])


def _create_skill_link(target, rel, name, source):
    target = local_path(target)
    if not target or not os.path.isdir(target):
        return "unavailable"
    rel = _skill_dir(target, rel)
    state = _skill_path_state(target, rel, name, source)
    if state != "missing":
        return state
    fds = []
    try:
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        fd = os.open(target, flags); fds.append(fd)
        for part in rel.split("/"):
            try:
                os.mkdir(part, dir_fd=fd)
            except FileExistsError:
                pass
            fd = os.open(part, flags, dir_fd=fd); fds.append(fd)
        # Check that the open root is still the visible checkout before writing.
        opened, visible = os.fstat(fds[0]), os.stat(target, follow_symlinks=False)
        if (opened.st_dev, opened.st_ino) != (visible.st_dev, visible.st_ino):
            return "unavailable"
        if not _skill_file_readable(source):
            return "source_missing"
        os.symlink(source, name, dir_fd=fd)
        return "created"
    except FileExistsError:
        return _skill_path_state(target, rel, name, source)
    except OSError:
        return "blocked"
    finally:
        for fd in reversed(fds):
            os.close(fd)


def _apply_worktree_skills(project, targets, config, data, trusted=False, repo=None, worktrees=None, available=None):
    try:
        _require_data_files(WORKTREE_FILE)
        repo, _, rows = _worktree_plan(project, targets, config, trusted, repo, worktrees, available)
        for row in rows:
            row["state"] = _fill_skill_link(row, repo)
            if row["state"] == "created":
                dst = _link_path(row["project"], row["dir"], row["name"])
                data.setdefault("links", {})[dst] = row["source"]
        good = {"created", "linked", "original"}
        return {"ok": all(r["state"] in good for r in rows), "rows": rows}
    except (ValueError, OSError) as e:
        return {"ok": False, "error": str(e), "rows": []}


def apply_worktree_skills(project, targets, config):
    with _worktree_transaction():
        data = read_json(WORKTREE_FILE)
        result = _apply_worktree_skills(project, targets, config, data)
        try:
            write_json(WORKTREE_FILE, data, ensure_ascii=False, indent=2)
        except OSError as e:
            result.update(ok=False, error=str(e))
        return result


def set_worktree_policy(project, config, enabled):
    with _worktree_transaction():
        try:
            repo = git_repository(project)
            if not repo or local_path(project) != repo["root"]:
                raise ValueError("select a repository checkout root")
            data = read_json(WORKTREE_FILE)
            old = data.setdefault("repos", {}).get(repo["common_dir"], {})
            if enabled:
                config = _validated_worktree_config(project, config)
                rows = git_worktrees(repo)
                if rows is None:
                    raise ValueError("could not read worktree list")
                # Enabling or changing a default never changes existing worktrees.
                old.update(config=config, project=repo["root"], seen=[r["path"] for r in rows], targets=[])
            old["enabled"] = bool(enabled)
            data["repos"][repo["common_dir"]] = old
            write_json(WORKTREE_FILE, data, ensure_ascii=False, indent=2)
            return {"ok": True}
        except (ValueError, OSError) as e:
            return {"ok": False, "error": str(e)}


def set_worktree_group_auto(project, enabled):
    with _worktree_transaction():
        try:
            repo = git_repository(project)
            if not repo or local_path(project) != repo["root"]:
                raise ValueError("select a repository checkout root")
            data = read_json(WORKTREE_FILE)
            policy = data.setdefault("repos", {}).setdefault(repo["common_dir"], {})
            if enabled:
                if not read_json(SETS_FILE, {}).get(repo["common_dir"]):
                    raise ValueError("no group assigned")
                rows = git_worktrees(repo)
                if rows is None:
                    raise ValueError("could not read worktree list")
                policy.update(project=repo["root"], seen=[row["path"] for row in rows])
            policy["group_auto"] = enabled
            write_json(WORKTREE_FILE, data, ensure_ascii=False, indent=2)
            return {"ok": True}
        except (ValueError, OSError) as e:
            return {"ok": False, "error": str(e)}


def _worktree_checkout_ready(common, path):
    gitdir = _git_read(path, "rev-parse", "--absolute-git-dir")
    if not gitdir:
        return False
    gitdir = local_path(gitdir.removesuffix("\n"))
    root = local_path(os.path.join(common, "worktrees"))
    return bool(gitdir and root and os.path.dirname(gitdir) == root and os.path.isfile(os.path.join(gitdir, "index")))


def set_worktree_override(project, target, mode, config=None):
    with _worktree_transaction():
        try:
            repo = git_repository(project)
            target = local_path(target)
            if not repo or local_path(project) != repo["root"]:
                raise ValueError("select a repository checkout root")
            rows = git_worktrees(repo)
            if rows is None or target not in {r["path"] for r in rows if r["available"]}:
                raise ValueError("worktree is unavailable")
            if mode not in ("inherit", "exclude", "custom"):
                raise ValueError("unknown worktree mode")
            entry = {"mode": mode}
            if mode == "custom":
                entry["config"] = _validated_worktree_config(project, config)
            data = read_json(WORKTREE_FILE)
            policy = data.setdefault("repos", {}).setdefault(repo["common_dir"], {})
            policy.setdefault("overrides", {})[target] = entry
            write_json(WORKTREE_FILE, data, ensure_ascii=False, indent=2)
            return {"ok": True}
        except (ValueError, OSError) as e:
            return {"ok": False, "error": str(e)}


def _prune_group_seen(policy, rows, now):
    seen = set(policy.get("seen", []))
    present = {row["path"] for row in rows}
    protected = set(policy.get("overrides", {}))
    gone = dict(policy.get("gone_at", {}))
    for path in list(gone):
        if path not in seen or path in present or path in protected:
            del gone[path]
    for path in seen - present - protected:
        since = gone.setdefault(path, now)
        if now - since >= 30 * 24 * 60 * 60:
            seen.remove(path)
            policy.get("results", {}).pop(path, None)
            del gone[path]
    policy["seen"] = sorted(seen)
    if gone:
        policy["gone_at"] = gone
    else:
        policy.pop("gone_at", None)


def _worktree_watch_snapshot():
    policies = read_json(WORKTREE_FILE).get("repos", {})
    snapshot = {}
    for common, policy in policies.items():
        if not policy.get("group_auto"):
            continue
        try:
            snapshot[common] = os.stat(os.path.join(common, "worktrees")).st_mtime_ns
        except OSError:
            snapshot[common] = None
    return snapshot


def _worktree_wait_for_next_poll(interval=WORKTREE_POLL_SECONDS):
    deadline = time.monotonic() + interval
    previous = _worktree_watch_snapshot()
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(2, remaining) if previous else remaining)
        current = _worktree_watch_snapshot()
        if current != previous:
            return
        previous = current


def auto_apply_worktrees_once():
    pending = []
    checkout_pending = False
    with _worktree_transaction():
        data = read_json(WORKTREE_FILE)
        _require_data_files(WORKTREE_FILE)
        before = json.dumps(data, sort_keys=True)
        for common, policy in data.get("repos", {}).items():
            group_auto = bool(policy.get("group_auto"))
            if not group_auto and not policy.get("enabled"):
                continue
            repo = git_repository(policy.get("project"))
            if not repo or repo["common_dir"] != common:
                continue
            rows = git_worktrees(repo)
            if rows is None:
                continue
            available = {r['path'] for r in rows if r['available']}
            seen = set(policy.get("seen", []))
            if group_auto:
                _prune_group_seen(policy, rows, time.time())
                seen = set(policy.get("seen", []))
                group = read_json(SETS_FILE, {}).get(common)
                if group:
                    for row in rows:
                        path = row["path"]
                        if row["available"] and path not in seen:
                            if _worktree_checkout_ready(common, path):
                                pending.append((common, path, group))
                            else:
                                checkout_pending = True
                continue
            targets = set(policy.get("targets", []))
            for row in rows:
                path = row["path"]
                if not row["available"]:
                    continue
                if path not in seen:
                    targets.add(path); seen.add(path)
                if path not in targets:
                    continue
                override = policy.get("overrides", {}).get(path, {})
                if override.get("mode") == "exclude":
                    continue
                config = override.get("config", policy.get("config"))
                result = _apply_worktree_skills(repo["root"], [path], config, data, trusted=True,
                                                repo=repo, worktrees=rows, available=available)
                results = policy.setdefault("results", {})
                previous = results.get(path, {})
                # Keep the last application time stable when a poll changes nothing.
                states = [{**r, "state": "linked" if r["state"] == "created" else r["state"]}
                          for r in result["rows"]]
                summary = {"ok": result["ok"], "error": result.get("error", ""), "rows": states}
                if any(previous.get(k) != v for k, v in summary.items()):
                    results[path] = {**summary, "at": time.time()}
            policy.update(seen=sorted(seen), targets=sorted(targets))
        if json.dumps(data, sort_keys=True) != before:
            write_json(WORKTREE_FILE, data, ensure_ascii=False, indent=2)
    if pending:
        _require_data_files(WORKTREE_FILE, SETS_FILE, SETS_FILE + '.restore')
    results = [(common, path, group, assign_set(group, path)) for common, path, group in pending]
    if results:
        with _worktree_transaction():
            data = read_json(WORKTREE_FILE)
            assigned = read_json(SETS_FILE, {})
            changed = False
            for common, path, group, (ok, error) in results:
                policy = data.get("repos", {}).get(common, {})
                if not policy.get("group_auto") or assigned.get(common) != group:
                    continue
                policy["seen"] = sorted(set(policy.get("seen", [])) | {path})
                policy.setdefault("results", {})[path] = {"kind": "group", "ok": ok, "error": error, "rows": [], "at": time.time()}
                changed = True
            if changed:
                write_json(WORKTREE_FILE, data, ensure_ascii=False, indent=2)
    return checkout_pending


def _worktree_retry_interval(pending, started, now):
    if not pending:
        return WORKTREE_POLL_SECONDS, None
    if started is None:
        started = now
    remaining = 60 - (now - started)
    return (min(2, remaining) if remaining > 0 else WORKTREE_POLL_SECONDS), started


def _worktree_apply_loop():
    retry_started = None
    while True:
        try:
            pending = auto_apply_worktrees_once()
        except Exception as e:
            print(f"agent-hud: worktree skill application failed: {e}", file=sys.stderr)
            traceback.print_exc()
            pending = False
        interval, retry_started = _worktree_retry_interval(pending, retry_started, time.monotonic())
        _worktree_wait_for_next_poll(interval)


def collect_worktrees(project):
    repo = git_repository(project)
    if not repo:
        return None
    data = read_json(WORKTREE_FILE)
    policy = data.get("repos", {}).get(repo["common_dir"], {})
    candidates = dict(skill_sources(project))
    # Actual project entries take priority here: the selected source is pinned,
    # not replaced later by a same-named skill from another installation.
    for rel in GROUP_LINK_DIRS:
        root = os.path.join(project, rel)
        if os.path.islink(root) or not os.path.isdir(root):
            continue
        for name in os.listdir(root):
            src = local_path(os.path.join(root, name))
            if _skill_file_readable(src):
                candidates[name] = src
    skills = [{"name": n, "source": s, "selected": any(
        _skill_path_state(project, d, n, s) in ("linked", "original") for d in GROUP_LINK_DIRS)}
        for n, s in sorted(candidates.items()) if _valid_skill_name(n) and local_path(s)]
    rows = git_worktrees(repo)
    if rows is not None:
        # Previously known but now removed/pruned checkouts remain visible and
        # disabled. Listing history never probes or recreates these paths.
        current = {r["path"] for r in rows}
        historical = set(policy.get("seen", [])) | set(policy.get("overrides", {}))
        for path in sorted(historical - current):
            rows.append({"path": path, "branch": "", "detached": False, "available": False})
        for row in rows:
            override = policy.get("overrides", {}).get(row["path"], {})
            row["mode"] = override.get("mode", "inherit")
            config = override.get("config", policy.get("config"))
            row["config"] = config
            row["result"] = policy.get("results", {}).get(row["path"])
            config = config or {"skills": [sk for sk in skills if sk.get("selected")], "dirs": link_dirs(project)}
            row["skills"] = [{"name": sk["name"], "dir": d,
                              "state": _skill_path_state(row["path"], d, sk["name"], sk["source"])}
                             for d in config["dirs"] for sk in config["skills"]] if config and row["available"] else []
    return {"common_dir": repo["common_dir"], "rows": rows or [], "query_failed": rows is None,
            "task_group": read_json(SETS_FILE, {}).get(repo["common_dir"]),
            "can_apply": local_path(project) == repo["root"], "enabled": bool(policy.get("enabled")), "group_auto": bool(policy.get("group_auto")),
            "config": policy.get("config"), "skills": skills, "poll_seconds": WORKTREE_POLL_SECONDS}


# 스킬 이름+설명의 참고용 토큰 수. 서버는 표준 라이브러리만 쓰고, 세는 일은 setup이 만든
# 별도 venv의 tiktoken에 맡긴다(`agent-hud tokens setup`). 설치하지 않았으면 숫자를 지어내지 않고
# "측정 안 함"으로 보여준다. 세는 대상은 SKILL.md 앞머리의 name + 줄바꿈 + description 뿐이고
# (본문 제외) 어떤 에이전트의 실제 로드량·청구액도 아니다.
TOKEN_ENCODING = "o200k_base"
TOKENIZER_REQUIREMENT = "tiktoken>=0.8,<1"     # 버전 범위는 여기 한 곳에만 둔다
TOKENIZER_VENV = os.path.join(TOOL_DIR, "tokenizer-venv")
TOKENIZER_CACHE = os.path.join(TOOL_DIR, "tokenizer-cache")
TOKEN_CACHE_MAX = 4096
TOKEN_FAIL_SECONDS = 15
TOKEN_INCOMPLETE = ("unreadable", "no_frontmatter", "frontmatter_unclosed", "name_missing", "desc_missing")

# venv의 파이썬에서 도는 고정 코드. stdin의 JSON 문자열 목록을 읽어 토큰 수 목록을 stdout에 낸다.
# count 모드는 소켓 연결을 막아 어휘 파일이 없을 때 몰래 내려받지 않고 "cache"로 실패한다.
# 특수 토큰처럼 생긴 글자(<|endoftext|> 등)도 보통 글자로 센다.
_TOKEN_SNIPPET = r"""
import json, os, sys
mode, cache, name = sys.argv[1:4]
os.environ["TIKTOKEN_CACHE_DIR"] = cache
def fail(code):
    print(json.dumps({"error": code})); sys.exit(3)
try:
    import tiktoken
except Exception:
    fail("import")
if mode == "count":
    import socket
    def deny(*a, **k): raise OSError("offline")
    socket.socket.connect = deny
    socket.getaddrinfo = deny
try:
    enc = tiktoken.get_encoding(name)
except Exception:
    fail("cache" if mode == "count" else "download")
if mode == "count":
    texts = json.load(sys.stdin)
    print(json.dumps({"counts": [len(enc.encode(t, disallowed_special=())) for t in texts]}))
else:
    print(json.dumps({"ok": True}))
"""

_token_lock = threading.Lock()
_token_counts = {}          # 글자 그대로 -> 토큰 수. TOKEN_CACHE_MAX 넘으면 오래된 것부터 버린다
_token_failed = (0.0, "")   # (실패한 시각, 상태). 폴링(2초)마다 프로세스를 새로 띄우지 않으려고 잠시 기억


def _tokenizer_python():
    py = os.path.join(TOKENIZER_VENV, "bin", "python")
    return py if os.access(py, os.X_OK) else None


NET_ENV = {"HOME", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR",
           "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE"}


def _run_tokenizer(mode, texts=None, timeout=30):
    """-> (결과 dict 또는 None, 실패 상태: setup / import / cache / download / error)."""
    py = _tokenizer_python()
    if not py:
        return None, "setup"
    # 키 같은 환경변수가 하위 프로세스로 가지 않게 PATH만 넘긴다. 어휘를 내려받는 warm은 프록시·인증서만 더한다.
    keep = ["PATH"] + ([] if mode == "count" else [k for k in os.environ if k.upper() in NET_ENV])
    env = {k: os.environ[k] for k in keep if k in os.environ}
    try:
        p = subprocess.run([py, "-I", "-c", _TOKEN_SNIPPET, mode, TOKENIZER_CACHE, TOKEN_ENCODING],
                           input=json.dumps(texts or []), capture_output=True, text=True,
                           env=env, timeout=timeout)
        out = json.loads(p.stdout or "{}")
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None, "error"
    if p.returncode != 0 or not isinstance(out, dict):
        return None, out.get("error", "error") if isinstance(out, dict) else "error"
    return out, ""


def count_tokens(texts):
    """-> (상태, {글자: 토큰 수}). 상태가 "ok"가 아니면 수는 비어 있다. 한 번에 모아서 센다."""
    global _token_failed
    texts = set(texts)
    with _token_lock:
        got = {t: _token_counts[t] for t in texts if t in _token_counts}
        missing = [t for t in texts if t not in got]
        if missing:
            when, state = _token_failed
            if state and _cache_fresh(when, TOKEN_FAIL_SECONDS, time.time()):
                return state, {}
            out, state = _run_tokenizer("count", missing)
            if out is None or len(out.get("counts", [])) != len(missing):
                _token_failed = (time.time(), state or "error")
                return _token_failed[1], {}
            _token_failed = (0.0, "")
            for t, n in zip(missing, out["counts"]):
                got[t] = _token_counts[t] = n
            while len(_token_counts) > TOKEN_CACHE_MAX:
                _token_counts.pop(next(iter(_token_counts)))
        elif not _tokenizer_python():
            return "setup", {}
        return "ok", got


def token_setup_command():
    """이 서버가 쓰는 데이터 폴더에 맞는, 사용자가 그대로 칠 setup 명령."""
    if brew_prefix():
        return "agent-hud tokens setup"
    cmd = f"python3 {shlex.quote(os.path.abspath(__file__))} tokens setup"
    return f"AGENT_HUD_HOME={shlex.quote(TOOL_DIR)} {cmd}" if os.environ.get("AGENT_HUD_HOME") else cmd


def _loaded_count(rows):
    """이 프로젝트에서 Claude Code가 실제로 읽는 스킬 수.

    스킬은 본문이 아니라 **이름과 설명이 세션 시작 때 전부** 컨텍스트에 올라간다
    (agentskills.io 명세의 progressive disclosure). 그래서 안 쓰는 스킬도 비용이다.
    꺼진 플러그인의 스킬은 빠진다. permissions.deny로 차단한 스킬은 목록에 남으므로
    빼지 않는다(센티널 실측, ADR 10).
    """
    return sum(1 for row in rows for sk in row["skills"]
               if not _claude_off(row, sk) and "Claude Code" in (sk.get("agents") or []))


def _claude_off(row, sk):
    """Claude Code가 시작할 때 설명을 읽지 않는 스킬: 꺼진 플러그인, skillOverrides로 끈 스킬,
    머리말의 disable-model-invocation. 다른 에이전트는 상관없다."""
    return row["enabled"] is False or sk.get("enabled") is False or bool(sk.get("manual_only"))


def _attach_tokens(rows):
    """모든 스킬에 sk["tokens"](없으면 None)를 달고 요약을 돌려준다. 에이전트별 수는 지금 설정에서
    그 에이전트가 볼 수 있는 스킬이고(못 센 것도 든다), 세션에서 실제로 올라간 양이 아니다. 같은 SKILL.md는 한 번만 센다."""
    skills = [(row, sk) for row in rows for sk in row["skills"]]
    text = {id(sk): None if {i["code"] for i in sk.get("issues", [])} & set(TOKEN_INCOMPLETE)
            else sk["name"] if sk.get("override") == "name-only"     # 이름만 올라간다(측정)
            else sk["name"] + "\n" + sk["desc"] for _, sk in skills}
    state, counts = count_tokens([t for t in text.values() if t is not None])
    seen = {}
    for row, sk in skills:
        sk["tokens"] = counts.get(text[id(sk)])
        # 플러그인과 그 링크는 같은 파일이어도 Claude Code가 따로 읽는다(센티널 실측)
        e = seen.setdefault((os.path.realpath(os.path.join(sk["path"], "SKILL.md")), bool(row["name"])),
                            {"tokens": sk["tokens"], "agents": set()})
        e["agents"] |= {a for a in sk["agents"] if not (a == "Claude Code" and _claude_off(row, sk))}
    measured = [e for e in seen.values() if e["tokens"] is not None]
    # skills는 볼 수 있는 스킬 전부(못 센 것 포함), measured는 그중 센 것, tokens는 센 것만의 합이다.
    per_agent = {}
    for a in SKILL_AGENTS:
        have = [e for e in seen.values() if a in e["agents"]]
        got = [e for e in have if e["tokens"] is not None]
        per_agent[a] = {"skills": len(have), "measured": len(got),
                        "tokens": sum(e["tokens"] for e in got) if state == "ok" else None}
    return {"encoding": TOKEN_ENCODING, "state": state, "setup": token_setup_command(),
            "skills": len(seen), "measured": len(measured),
            "total": sum(e["tokens"] for e in measured) if state == "ok" else None, "agents": per_agent}


def _section_state(skills):
    """에이전트별로 all / some / none. 교집합만 쓰면 12개 중 3개가 막혔을 때
    나머지 9개가 멀쩡한데도 섹션 전체가 '못 봄'으로 보인다."""
    sets = [set(sk["agents"]) for sk in skills]
    out = {}
    for a in SKILL_AGENTS:
        n = sum(1 for x in sets if a in x)
        out[a] = "all" if sets and n == len(sets) else ("some" if n else "none")
    return out


def _codex_skill_rules():
    config = _codex_config().get("skills")
    entries = config.get("config") if isinstance(config, dict) else None
    rules = []
    for e in entries if isinstance(entries, list) else ():
        if isinstance(e, dict) and isinstance(e.get("enabled"), bool):
            selectors = [(k, e[k]) for k in ("path", "name") if isinstance(e.get(k), str)]
            if len(selectors) == 1:
                k, v = selectors[0]
                rules.append((k, v, e["enabled"]))
    return rules


def _codex_skill_enabled(rules, name, path):
    for key, value, enabled in reversed(rules):
        if (key == "name" and name == value) or (key == "path" and os.path.realpath(path) == os.path.realpath(os.path.expanduser(value))):
            return enabled
    return True


def _skills_disabled_elsewhere(project_dir):
    """Codex 설정 규칙과 Copilot이 숨기는 스킬 이름."""
    def names(path, *keys):
        v = read_json(path, {})
        for k in keys:
            v = v.get(k) if isinstance(v, dict) else None
        return {x for x in v if isinstance(x, str)} if isinstance(v, list) else set()
    cop = names(os.path.join(HOME, ".copilot", "settings.json"), "disabledSkills") | \
        names(os.path.join(project_dir, ".github", "copilot", "settings.json"), "disabledSkills")
    return _codex_skill_rules(), {"Copilot": cop}


def _agy_project_exclusions(project_dir, rel):
    """Only valid project exclusions are applied; invalid settings stay unknown."""
    try:
        path = _project_file_path(project_dir, rel)
        return _agy_json_object(_regular_file_text(path), rel).get("exclude", [])
    except (OSError, ValueError):
        return []


def _skill_root_index(project_dir):
    """스킬 폴더들을 훑어 {이름: (볼 수 있는 에이전트, 어느 폴더)}."""
    found = {}
    skill_excludes = _agy_project_exclusions(project_dir, ".agents/skills.json")
    plugin_excludes = _agy_project_exclusions(project_dir, ".agents/plugins.json")
    for rel, agents in SKILL_ROOTS_PROJECT:
        _scan_skill_root(os.path.join(project_dir, rel.replace("/", os.sep)), rel, agents, found, workdir=project_dir,
                         agy_exclude=skill_excludes if "Antigravity" in agents else ())
    for rel, agents in SKILL_ROOTS_HOME:
        if rel == ".codex/skills":
            agents = ["Cursor"] + ([] if os.environ.get("CODEX_HOME") else ["Codex"])
        _scan_skill_root(os.path.join(HOME, rel.replace("/", os.sep)), "~/" + rel, agents, found,
                         agy_exclude=skill_excludes if "Antigravity" in agents and rel != ".gemini/antigravity-cli/skills" else ())
    builtin = os.path.join(HOME, ".gemini", "antigravity-cli", "builtin", "skills")
    _scan_skill_root(builtin, "~/.gemini/antigravity-cli/builtin/skills", ["Antigravity"], found,
                     agy_exclude=skill_excludes)
    codex_home = os.environ.get("CODEX_HOME")
    if codex_home:
        _scan_skill_root(os.path.join(codex_home, "skills"), "$CODEX_HOME/skills", ["Codex"], found)
    try:
        plugins = _agy_plugin_inventory(project_dir)
        for plugin in plugins:
            name, directory = plugin["name"], plugin["path"]
            excluded = any(("/" not in rule and name == rule) or ("/" in rule and _agy_path_rule_matches(directory, rule))
                           for rule in plugin_excludes)
            if not plugin["disabled"] and not excluded:
                root = os.path.join(directory, "skills")
                _scan_skill_root(root, root, ["Antigravity"], found)
    except (OSError, ValueError):
        pass
    _scan_codex_bundled(found, project_dir)
    return found


def collect_skills(ctx):
    """스킬 한 탭. 플러그인이 준 것과 단독으로 놓인 것을 한 화면에 둔다 --
    사용자에게 그 둘은 '스킬'이라는 한 가지이고, 출처만 다르다."""
    project_dir = default_project_dir(ctx)
    index = _skill_root_index(project_dir)
    sources = skill_sources(project_dir)
    codex_rules, by_name_off = _skills_disabled_elsewhere(project_dir)
    enabled, has_local = plugin_state(project_dir)
    installed = read_json(os.path.join(CLAUDE_DIR, "plugins", "installed_plugins.json")).get("plugins", {})
    marketplaces = read_json(os.path.join(CLAUDE_DIR, "plugins", "known_marketplaces.json"))
    sets = read_sets()
    loaded = plugin_skills()

    copies = _plugin_copies(index)
    managed = link_dirs(project_dir)
    reachable = {a for rel, agents in SKILL_ROOTS_PROJECT if rel in managed for a in agents}

    def decorate(skill, hit, base_agents=()):
        agents = list(base_agents) + [a for a in (hit["agents"] if hit else []) if a not in base_agents]
        real_md = os.path.realpath(os.path.join(skill["path"], "SKILL.md"))
        agents = [a for a in agents if not ((a == "Codex" and not _codex_skill_enabled(codex_rules, skill.get("name"), real_md)) or skill.get("name") in by_name_off.get(a, ()))]
        skill["agents"] = agents
        skill["real_source"] = os.path.realpath(skill["path"])
        skill["observed_sources"] = {
            "Codex": sorted({os.path.realpath(os.path.dirname(path)) for path in (hit["codex_discovered"] if hit else ())
                             if _codex_skill_enabled(codex_rules, skill.get("name"), path)}),
            "Claude Code": [os.path.realpath(os.path.dirname(hit["claude_path"]))
                            if hit and hit.get("claude_path") else skill["real_source"]]
                           if "Claude Code" in agents else [],
        }
        skill["missing"] = [a for a in SKILL_AGENTS if a not in agents and a in reachable]
        skill["roots"] = hit["roots"] if hit else []
        source = sources.get(skill["id"])
        dirs = _share_dirs(project_dir, source) if source and _valid_skill_name(skill["id"]) else []
        states = {d: _skill_path_state(project_dir, d, skill["id"], source) for d in dirs}
        skill["shared"] = bool(source) and _valid_skill_name(skill["id"]) and all(
            state in ("linked", "original") for state in states.values())
        # 같은 이름의 다른 파일과는 연결 상태를 합치지 않는다.
        skill["linkable"] = bool(dirs) and _same_skill_file(os.path.join(source, "SKILL.md"), real_md)
        if skill["linkable"]:
            skill["share_states"] = states
            skill["share_source"] = local_path(source)
        skill["folder"] = hit["name"] if hit else skill["id"]
        READABLE_PATHS.add(os.path.join(skill["path"], "SKILL.md"))
        return skill

    rows = []
    for name, entries in installed.items():
        entry = entries[0] if entries else {}
        install_path = entry.get("installPath", "")
        mp_name = name.split("@", 1)[1] if "@" in name else None
        mp_src = (marketplaces.get(mp_name) or {}).get("source", {})
        skills = _list_skills(loaded.get(name, {}))
        for sk in skills:
            # 플러그인 폴더 자체는 Claude Code만 읽는다. 스킬 폴더에 링크나 복사본이 있으면
            # 그 폴더를 읽는 에이전트를 더한다.
            decorate(sk, index.get(copies.get(os.path.join(sk["path"], "SKILL.md"))), ["Claude Code"])
            sk["manual_only"] = _manual_only(os.path.join(sk["path"], "SKILL.md"))
        rows.append({
            "name": name,
            "section_state": _section_state(skills),
            "components": plugin_components(install_path),
            "version": entry.get("version", "?"),
            "enabled": bool(enabled.get(name, False)),
            "modes": [m for m, v in sets.items() if name in _included(v, "plugins")],
            "source": mp_src.get("repo") or mp_src.get("path") or mp_name or "?",
            "skills": skills,
        })

    # 플러그인에 속하지 않은 스킬들. Claude Code가 읽는 것에는 스위치가 있다(skillOverrides).
    overrides = skill_overrides(project_dir)[0]
    loose = []
    for sid, hit in _loose_entries(index):
        # 행 id에는 겹친 이름을 가르는 @폴더가 붙을 수 있으니 실제 폴더 이름과 비교한다
        name, desc, issues = _skill_meta(hit["path"], os.path.basename(os.path.dirname(hit["path"])))
        if hit["roots"][0].startswith("Codex "):   # Codex는 선언한 이름을 쓰고 폴더 이름과 달라도 된다
            name, issues = hit["name"], [i for i in issues if i["code"] != "name_mismatch"]
        sk = decorate({"id": sid, "name": name, "desc": desc, "issues": issues,
                       "path": os.path.dirname(hit["path"])}, hit)
        if any(root.startswith("Codex plugin ") for root in hit["roots"]):
            sk["fixed"] = "codex-global"
        if "Claude Code" in sk["agents"]:
            # skillOverrides 키는 SKILL.md 의 name 이 아니라 폴더(링크) 이름이다(Claude Code 2.1.346 실측)
            sk["override"] = overrides.get(hit["name"]) if overrides.get(hit["name"]) in SKILL_OVERRIDE_VALUES else "on"
            sk["enabled"] = sk["override"] not in SKILL_HIDDEN
            sk["manual_only"] = _manual_only(hit["path"])
        loose.append(sk)
    if loose:
        rows.append({
            "name": "", "version": "", "enabled": None,
            "section_state": _section_state(loose),
            "modes": [], "source": ", ".join(sorted({r for sk in loose for r in sk["roots"]})),
            "skills": loose,
        })

    tokens = _attach_tokens(rows)
    return {
        "title": "Skills (who can see them)",
        "rows": rows,
        "agents": SKILL_AGENTS,
        "loaded": _loaded_count(rows),
        "project_skill_options": _project_snapshot_skills(project_dir, index, overrides),
        "snapshot_current_skills": _snapshot_current_members(project_dir, overrides)["shown_skills"],
        "tokens": tokens,
        "load": session_load(project_dir, tokens),
        "has_local": has_local,
        "project_dir": project_dir,
        "known_projects": known_projects(),
        "worktrees": collect_worktrees(project_dir),
        "link_dirs": [{"dir": rel, "on": rel in managed, "agents": agents}
                      for rel, agents in SKILL_ROOTS_PROJECT if rel in GROUP_LINK_DIRS],
        "link_dirs_auto_off": project_dir not in read_json(LINK_DIRS_FILE, {}) and ".claude/skills" not in managed,
        "claude_connect": claude_connect_state(project_dir),
    }


def collect_instructions(ctx):
    project_dir = default_project_dir(ctx)
    rows = [
        _file_row(os.path.join(CLAUDE_DIR, "CLAUDE.md"), os.path.join(CLAUDE_DIR, "CLAUDE.md")),
        _file_row(os.path.join(HOME, ".codex", "AGENTS.md"), os.path.join(HOME, ".codex", "AGENTS.md"), "Codex"),
        _file_row(os.path.join(HOME, ".gemini", "GEMINI.md"), os.path.join(HOME, ".gemini", "GEMINI.md"), "Antigravity"),
        _file_row("CLAUDE.md", os.path.join(project_dir, "CLAUDE.md")),
    ]
    sub_rows, truncated = _instruction_rows(project_dir)
    rows = _with_link_targets(rows + sub_rows)
    excludes = claude_md_excludes(project_dir)
    claude_reads = session_instructions(project_dir)["Claude Code"]
    seen_real = {os.path.realpath(r["path"]) for r in rows}
    # 위 목록이 안 훑는 곳: 상위 폴더, .claude/ 안, 규칙 폴더
    rows += [_file_row(f, f) for f in claude_reads if f not in seen_real]
    row_real = {os.path.realpath(r["path"]) for r in rows}
    by_name = {r["name"]: r for r in rows}
    imports_approved = _external_imports_approved(project_dir)
    project_real = os.path.realpath(project_dir) + os.sep
    for r in rows:   # 어느 칸에 그릴지: 이 프로젝트 안이면 project, 아니면 이 컴퓨터 전체
        r["related"] = [d for d in _related_docs(r["path"], project_dir) if os.path.realpath(d) not in row_real] if r["exists"] else []
        READABLE_PATHS.update(r["related"])
        r["scope"] = "project" if r["path"].startswith(project_dir.rstrip(os.sep) + os.sep) else "global"
        # 직접 제외했거나, 제외된 파일의 @대상으로만 닿는 파일. 다른 에이전트가 읽는 것과는 별개다.
        # 다른 도구의 파일은 그 경로를 직접 제외했을 때만이다. 링크 대상이 제외돼도 Claude Code와는 무관하다.
        direct = (_claude_excluded(r["path"], excludes) if r["tool"] in ("Claude Code", "")
                  else any(p.fullmatch(r["path"]) for p in excludes))
        r["claude_excluded"] = direct or (bool(r.get("via")) and os.path.realpath(r["path"]) not in claude_reads
                                          and all(by_name.get(n, {}).get("claude_excluded") for n in r["via"]))
        r["import_unconfirmed"] = (bool(r.get("via")) and not r["claude_excluded"] and not imports_approved
                                   and os.path.realpath(r["path"]) not in claude_reads
                                   and not os.path.realpath(r["path"]).startswith(project_real))
    agents = _list_agents(os.path.join(CLAUDE_DIR, "agents")) + _list_agents(os.path.join(project_dir, ".claude", "agents"))
    for a in agents:
        READABLE_PATHS.add(a["path"])
    projects = known_projects()
    sync_project = local_path(project_dir) if project_dir in projects else None
    if sync_project in ("/", local_path(HOME)):
        sync_project = None
    return {
        "title": "Instructions & agents (read-only)",
        "files": rows,
        "truncated": truncated,
        "agents": agents,
        "project_dir": project_dir,
        "known_projects": projects,
        "sync_project": sync_project,
    }


def read_content(path):
    if path not in READABLE_PATHS:
        return None, "path not allowed"
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read(50_000)
        return text, ""
    except Exception as e:
        return None, str(e)


PANELS = [collect_groups, collect_skills, collect_instructions, collect_update]


def known_plugin_names():
    installed = read_json(os.path.join(CLAUDE_DIR, "plugins", "installed_plugins.json")).get("plugins", {})
    return set(installed.keys())


# 플러그인 on/off는 프로젝트 단위다. `claude plugin enable`은 사용자 전역 파일에 쓰므로
# 쓰지 않는다 -- `enabledPlugins`는 어느 설정 파일에나 넣을 수 있고(공식 문서 "Any file"),
# 프로젝트 값이 전역을 이긴다. 실측으로 확인했다(ADR 10 덧4).
# 쓰는 곳은 `settings.local.json` -- Claude Code가 만드는 개인용 파일이고 커밋되지 않는다.
LOCAL_SETTINGS = os.path.join(".claude", "settings.local.json")


def plugin_state(project_dir):
    """이 프로젝트에서 실제로 적용되는 플러그인 on/off. -> (상태, 이 프로젝트가 직접 정했나)"""
    user = read_json(os.path.join(CLAUDE_DIR, "settings.json")).get("enabledPlugins", {})
    shared = read_json(os.path.join(project_dir, ".claude", "settings.json")).get("enabledPlugins", {})
    local = read_json(os.path.join(project_dir, LOCAL_SETTINGS)).get("enabledPlugins", {})
    return {**user, **shared, **local}, bool(local)   # 로컬 > 프로젝트 공유 > 사용자


def set_plugins(changes, project_dir):
    try:
        with _group_transaction():
            return _set_plugins(changes, project_dir)
    except OSError as e:
        return False, str(e)


def _set_plugins(changes, project_dir):
    """{플러그인: bool}을 이 프로젝트의 settings.local.json에 병합한다."""
    if not project_dir or not os.path.isdir(project_dir):
        return False, "project not found"
    known = known_plugin_names()
    unknown = [n for n in changes if n not in known]
    if unknown:
        return False, "unknown plugin: " + ", ".join(unknown[:3])
    if not changes:     # 플러그인이 없는 사용자에게 Claude 설정 파일을 만들지 않는다
        return True, ""
    data = read_json(os.path.join(project_dir, LOCAL_SETTINGS), {})
    data.setdefault("enabledPlugins", {}).update({k: bool(v) for k, v in changes.items()})
    return _write_local(project_dir, data)


def _write_local(project_dir, data):
    try:
        path = _project_file_path(project_dir, LOCAL_SETTINGS)
        current = _regular_file_text(path)
        parsed = json.loads(current) if current is not None else {}
        if not isinstance(parsed, dict):
            raise ValueError('settings must be a JSON object')
        if parsed == data:
            return True, ""
        _replace_text(path, json.dumps(data, ensure_ascii=False, indent=2))
    except Exception as e:
        return False, str(e)
    return True, ""


# 플러그인 밖 스킬(사용자·프로젝트 스킬)은 skillOverrides로 목록에서 뺄 수 있다. 이 두 값이면
# 빠지는 것을 Claude Code로 직접 확인했다(ADR 10, tests/manual/skill_visibility.sh). 플러그인
# 스킬에는 듣지 않아서 플러그인은 여전히 통째로 끈다.
SKILL_HIDDEN = ("off", "user-invocable-only")
SKILL_OVERRIDE_VALUES = ("on", "name-only", "user-invocable-only", "off")


def _manual_only(skill_md):
    """SKILL.md 머리말의 disable-model-invocation: true. 사용자가 /이름 으로 부를 때만 읽히는 스킬이다."""
    try:
        with open(skill_md, encoding="utf-8") as f:
            head = f.read(META_READ_MAX)
    except OSError:
        return False
    body = head.split("\n---", 1)[0]
    return re.search(r"^disable-model-invocation:\s*true\s*$", body, re.M) is not None


def skill_overrides(project_dir):
    """-> (실제로 적용되는 값, 공유 settings.json의 값). 로컬이 공유를 이긴다(직접 확인)."""
    shared = read_json(os.path.join(project_dir, ".claude", "settings.json")).get("skillOverrides")
    local = read_json(os.path.join(project_dir, LOCAL_SETTINGS)).get("skillOverrides")
    shared = shared if isinstance(shared, dict) else {}
    local = local if isinstance(local, dict) else {}
    return {**shared, **local}, shared


def _plugin_copies(index):
    """스킬 폴더에 놓인 플러그인 스킬의 링크나 복사본 -> {플러그인 SKILL.md: index 키}.
    이름만 같고 내용이 다른 스킬과, Claude Code가 읽는 폴더의 링크는 플러그인과 별개로 읽히므로 넣지 않는다(센티널 실측)."""
    out = {}
    for skills in plugin_skills().values():
        for sid, path in skills.items():
            md = os.path.join(path, "SKILL.md")
            for key, hit in index.items():
                if hit["name"] == sid and "Claude Code" not in hit["agents"] and _same_skill_file(hit["path"], md):
                    out[md] = key
    return out


def _loose_entries(index):
    copies = set(_plugin_copies(index).values())
    return [(sid, hit) for sid, hit in sorted(index.items()) if sid not in copies]


def loose_claude_skills(project_dir):
    """이 프로젝트에서 Claude Code가 읽는 플러그인 밖 스킬 -> {폴더(링크) 이름: 스킬 행}. 슬래시로 부르는 이름과
    skillOverrides 키가 이 이름이다."""
    return {hit["name"]: hit for _, hit in _loose_entries(_skill_root_index(project_dir)) if "Claude Code" in hit["agents"]}


def set_skill_overrides(changes, project_dir):
    try:
        with _group_transaction():
            return _set_skill_overrides(changes, project_dir)
    except OSError as e:
        return False, str(e)


def _set_skill_overrides(changes, project_dir):
    """{스킬 이름: bool 또는 skillOverrides 값}을 이 프로젝트의 settings.local.json에 쓴다.
    켤 때는 키를 지우고, 공유 설정이 끄고 있을 때만 "on"을 써서 이긴다."""
    if not project_dir or not os.path.isdir(project_dir):
        return False, "project not found"
    changes = {n: ("on" if v else "off") if isinstance(v, bool) else v for n, v in changes.items()}
    bad = [n for n, v in changes.items() if v not in SKILL_OVERRIDE_VALUES]
    if bad:
        return False, "unknown value for: " + ", ".join(bad[:3])
    unknown = [n for n in changes if n not in loose_claude_skills(project_dir)]
    if unknown:
        return False, "unknown skill: " + ", ".join(unknown[:3])
    shared = skill_overrides(project_dir)[1]
    data = read_json(os.path.join(project_dir, LOCAL_SETTINGS), {})
    ov = data.get("skillOverrides") if isinstance(data.get("skillOverrides"), dict) else {}
    for name, value in changes.items():
        if value != "on":
            ov[name] = value
        elif shared.get(name) in SKILL_OVERRIDE_VALUES and shared[name] != "on":     # 공유 설정의 값(name-only 포함)을 이기려면 "on"을 쓴다
            ov[name] = "on"
        else:
            ov.pop(name, None)
    if ov:
        data["skillOverrides"] = ov
    else:
        data.pop("skillOverrides", None)
    return _write_local(project_dir, data)


# 세트는 함께 쓰는 플러그인과 스킬의 묶음이다. 옛 modes.json은 {이름: [플러그인]} 이었고
# 지금은 {이름: {"plugins": [...], "skills": [...]}} 다. 옛 파일도 그대로 읽는다.
SETS_FILE = os.path.join(TOOL_DIR, "project-sets.json")  # {프로젝트: 세트 이름}
_group_lock = threading.RLock()
GROUP_INSTRUCTION_START = "<!-- Agent HUD Task Group: begin -->"
GROUP_INSTRUCTION_END = "<!-- Agent HUD Task Group: end -->"
CLAUDE_GROUP_RULE = ".claude/rules/agent-hud-task-group.md"


@contextmanager
def _group_transaction():
    with _group_lock, open(SETS_FILE + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


@contextmanager
def _try_group_transaction():
    """Skip read-side cleanup when a writer owns either lock."""
    if not _group_lock.acquire(blocking=False):
        yield False
        return
    try:
        with open(SETS_FILE + '.lock', 'a') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                yield False
                return
            try:
                yield True
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)
    finally:
        _group_lock.release()



def _current_plugin_path(path):
    """플러그인 캐시(plugins/cache/<마켓>/<플러그인>/<판>/...) 안의 폴더가 업데이트 전 판이면, 지금 로드되는 같은 이름의 스킬 폴더.
    업데이트는 새 판 폴더를 만들고 옛 폴더를 한동안 남기므로, 옛 폴더를 고른 스킬이 새 판과 이름이 겹치거나 옛 내용을 읽는다.
    스킬이 선언 경로로 옮겨 갔어도 플러그인 ID 와 이름으로 찾고, 새 판에 없으면 읽을 수 없는 경로를 돌려줘 없어짐으로 보이게 한다."""
    cache = os.path.join(CLAUDE_DIR, "plugins", "cache") + os.sep
    parts = path[len(cache):].split(os.sep) if isinstance(path, str) and path.startswith(cache) else []
    if len(parts) < 4:
        return path
    market, plugin, _, *rest = parts
    plugin_id = f"{plugin}@{market}"
    roots = [e.get("installPath", "") for e in read_json(os.path.join(CLAUDE_DIR, "plugins", "installed_plugins.json"))
             .get("plugins", {}).get(plugin_id, [])[:1] if e.get("installPath")]
    if not roots or any((path + os.sep).startswith(root + os.sep) for root in roots):
        return path
    return _loaded_plugin_skills().get(plugin_id, {}).get(rest[-1]) or os.path.join(roots[0], "skills", rest[-1])


def read_sets():
    raw = read_json(MODES_FILE, {})
    out = {}
    for name, v in raw.items():
        if isinstance(v, list):
            out[name] = {"plugins": list(v), "skills": []}
        else:
            out[name] = {"plugins": list(v.get("plugins", [])), "skills": list(v.get("skills", []))}
            if isinstance(v.get("sources"), dict) and v["sources"]:     # {스킬: 고른 원본 폴더}
                out[name]["sources"] = {sk: _current_plugin_path(src) for sk, src in v["sources"].items()}
            excluded = []
            if isinstance(v.get("excluded"), list):
                excluded = [m for m in out[name]["plugins"] + out[name]["skills"] if m in v["excluded"]]
                if excluded:
                    out[name]["excluded"] = excluded
            if isinstance(v.get("manual"), list):
                manual = [skill for skill in out[name]["skills"] if skill in v["manual"] and skill not in excluded]
                if manual:
                    out[name]["manual"] = manual
            if isinstance(v.get("plugin_skills"), dict):   # {플러그인: {스킬 폴더: manual|exclude}}
                chosen = {p: {sk: m for sk, m in skills.items() if m in ("manual", "exclude")}
                          for p, skills in v["plugin_skills"].items()
                          if p in out[name]["plugins"] and isinstance(skills, dict)}
                if any(chosen.values()):
                    out[name]["plugin_skills"] = {p: skills for p, skills in chosen.items() if skills}
            if isinstance(v.get("instructions"), str) and v["instructions"].strip():
                out[name]["instructions"] = v["instructions"]
            for key in ("agy_plugins", "codex_plugins"):
                if key in v:
                    selection = v[key]
                    if selection is None or (isinstance(selection, list) and all(isinstance(x, str) and x for x in selection)):
                        out[name][key] = copy.deepcopy(selection)
            if v.get("project_only") is True:
                out[name]["project_only"] = True
    return out


def _included(entry, key):
    """제외하지 않은 구성원. 제외분은 정의에만 남고 적용할 때는 그룹에 없는 것과 같다."""
    return [m for m in entry.get(key, ()) if m not in entry.get("excluded", ())]


def _loaded_plugin_skills():
    """설치된 플러그인 -> {스킬: 폴더} 중 Claude Code가 실제로 싣는 것. skills/ 바로 아래 폴더와,
    plugin.json·마켓플레이스 항목의 skills에 선언한 폴더(그 자체가 스킬이거나 바로 아래 폴더들)다.
    더 깊은 폴더의 SKILL.md는 Claude Code가 싣지 않으므로 스킬로 보이거나 링크되면 없던 스킬이 생긴다."""
    plugins_dir = os.path.join(CLAUDE_DIR, "plugins")
    markets = read_json(os.path.join(plugins_dir, "known_marketplaces.json"))
    out = {}
    for name, entries in read_json(os.path.join(plugins_dir, "installed_plugins.json")).get("plugins", {}).items():
        plugin, _, market = name.rpartition("@")
        location = (markets.get(market) or {}).get("installLocation")
        listed = read_json(os.path.join(location, ".claude-plugin", "marketplace.json")).get("plugins", []) if location else []
        from_market = next((item.get("skills") for item in listed if item.get("name") == plugin), None)
        skills = {}
        for e in entries[:1]:       # 설치 기록이 여럿이면 HUD 가 다른 곳에서도 쓰는 첫 설치판만 쓴다
            root = e.get("installPath", "")
            if not root:
                continue
            skills.update(_skill_source_folders(os.path.join(root, "skills")))
            for value in (read_json(os.path.join(root, ".claude-plugin", "plugin.json")).get("skills"), from_market):
                for declared in [value] if isinstance(value, str) else value if isinstance(value, list) else []:
                    folder = os.path.normpath(os.path.join(root, str(declared)))
                    if not (folder + os.sep).startswith(os.path.normpath(root) + os.sep):
                        continue        # 플러그인 밖을 가리키는 선언은 따라가지 않는다
                    if os.path.isfile(os.path.join(folder, "SKILL.md")):
                        skills[os.path.basename(folder)] = folder
                    else:
                        skills.update(_skill_source_folders(folder))
        out[name] = skills
    return out


def _split_plugins(entry, installed):
    """스킬을 따로 정해 나눠 켜는 플러그인. 설정이 하나라도 남아 있으면 나눠 켠다. 업데이트로 사라진 스킬의 설정도
    남은 설정이라, 플러그인이 갑자기 통째로 켜져 부르는 이름이 바뀌지 않는다. 카드에서 지우면 통째로 켠다."""
    chosen = entry.get("plugin_skills", {})
    return [p for p in _included(entry, "plugins") if chosen.get(p) and p in installed]


def _whole_plugin_paths(entry, installed):
    """이 그룹에서 플러그인째 켜지는 스킬의 원본 경로."""
    split = _split_plugins(entry, installed)
    return {local_path(path) for p in _included(entry, "plugins") if p not in split
            for path in installed.get(p, {}).values()}


# ponytail: Claude Code 2.1.346 에서 실측한 내장 스킬 이름. 새 판이 내장을 늘리면 이 목록을 다시 재야 한다.
# 같은 이름의 스킬을 링크하면 내장을 가리므로, 플러그인에서 펼친 스킬은 별칭으로 링크한다.
BUILTIN_SKILLS = frozenset((
    "batch", "claude-api", "claude-approvals", "code-review", "dataviz", "debug", "deep-research", "design",
    "design-sync", "doctor", "fewer-permission-prompts", "loop", "plugin-authoring", "run", "run-skill-generator",
    "simplify", "update-config", "verify", "workflow-authoring"))


def _link_name(plugin, name):
    """플러그인에서 펼친 스킬을 링크할 이름. 슬래시로 부르는 이름과 skillOverrides 키가 이 이름이다."""
    return f"{plugin.partition('@')[0]}-{name}" if name in BUILTIN_SKILLS else name


def _expand_group(project_dir, entry):
    """나눠 켜는 플러그인을 빼고 그 스킬을 skills·sources·manual에 더한 평평한 정의. 적용과 확인은 이것을 쓴다.
    split은 나눠 켜는 플러그인, needed는 그 플러그인 대신 링크해야 하는 {스킬: 플러그인}, expanded는 그중 스킬로
    따로 담지 않아 펼쳐 넣은 것, conflicts는 이름이 겹쳐 못 담은 스킬이다."""
    skills = _included(entry, "skills")
    flat = {k: v for k, v in entry.items() if k not in ("excluded", "plugin_skills")}
    flat.update(plugins=_included(entry, "plugins"), skills=list(skills), sources=dict(entry.get("sources", {})),
                manual=[m for m in entry.get("manual", ()) if m in skills], split=[], needed={}, expanded={}, aliased={},
                conflicts=[])
    # 링크할 .claude/skills를 관리하지 않으면 Claude 설정도 쓰지 않으므로 나누지 않는다
    if not entry.get("plugin_skills") or ".claude/skills" not in link_dirs(project_dir):
        return flat
    installed = _loaded_plugin_skills()
    sources = skill_sources(project_dir)
    flat["split"] = _split_plugins(entry, installed)
    for plugin in flat["split"]:
        flat["plugins"].remove(plugin)
        chosen = entry["plugin_skills"][plugin]
        for name, path in sorted(installed[plugin].items()):
            source = entry.get("sources", {}).get(name) or sources.get(name)
            same = name in entry.get("skills", ()) and bool(source) and local_path(source) == local_path(path)
            # 같은 스킬을 스킬로도 담았으면 더 좁게 고른 쪽(제외 > 이름 칠 때만 > 항상)을 따른다
            if chosen.get(name) == "exclude" or same and name in entry.get("excluded", ()):
                if same and name in flat["skills"]:
                    flat["skills"].remove(name)
                continue
            link = name if same else _link_name(plugin, name)       # 사용자가 스킬로 담은 것은 그 이름 그대로 둔다
            if link not in flat["skills"]:
                flat["skills"].append(link)
                flat["sources"][link] = path
                flat["expanded"][link] = plugin
                if link != name:
                    flat["aliased"][link] = name
            elif not same:
                flat["conflicts"].append(link)
                continue
            flat["needed"][link] = plugin
            if chosen.get(name) == "manual":
                flat["manual"].append(link)
    flat["manual"] = [m for m in flat["manual"] if m in flat["skills"]]
    return flat


GROUP_EXCLUDE_BLOCK = ("# Agent HUD Task Group: begin\n", "# Agent HUD Task Group: end\n")


def _group_excludes(project_dir, links):
    """그룹이 펼쳐 건 링크 -> 저장소 info/exclude에 적을 줄. git 저장소가 아니면 없다."""
    repo = git_repository(project_dir) if links else None
    if not repo:
        return []
    return sorted("/" + re.sub(r"([*?\[\\])", r"\\\1", os.path.relpath(
        os.path.join(local_path(project_dir), rel), repo["root"]).replace(os.sep, "/")) for rel in links)


_EXCLUDE_LINK = re.compile(r"^/(?:.+/)?\.(?:claude|agents)/skills/[^/]+$")   # HUD 가 링크마다 적는 줄의 모양


def _agy_only_owned_json(path, record):
    """True only while a HUD-created file contains solely HUD-owned entries."""
    if not record or not record.get("file_created") or not record.get("owned"):
        return False
    try:
        data = _agy_json_object(_regular_file_text(path), path)
        return set(data) == {"exclude"} and data["exclude"] == record["owned"]
    except (OSError, ValueError):
        return False


def _codex_only_owned_toml(path, record):
    """A user edit adopts a HUD-created file even when its values still parse."""
    if not record or not record.get("file_created") or not record.get("owned"):
        return False
    try:
        return _regular_file_text(path) == record.get("last_written_text")
    except (OSError, ValueError):
        return False


def _group_pending_agents(pending):
    """Read the agent bundle and the pre-upgrade single-agent journal."""
    if not pending:
        return {}
    if "agents" in pending:
        agents = pending["agents"]
        if not isinstance(agents, dict) or not agents or set(agents) - {"agy", "codex"}:
            raise ValueError("invalid pending agent records")
        return agents
    namespace = pending.get("namespace", "agy")
    if namespace not in ("agy", "codex"):
        raise ValueError("invalid pending agent")
    return {namespace: pending}


def _group_pending_writes(pending):
    agents = _group_pending_agents(pending)
    return [item for namespace in ("agy", "codex") for item in agents.get(namespace, {}).get("writes", [])]


def _agy_git_rule_check(project_dir, rel, restore):
    repo = git_repository(project_dir)
    identity = _checkout_identity(project_dir)
    if not repo or not identity:
        return False, "Git 저장소를 확인할 수 없습니다"
    exclude_path = os.path.join(repo["common_dir"], "info", "exclude")
    if os.path.realpath(exclude_path) != exclude_path:
        return False, f"Git 제외 경로가 심볼릭 링크입니다: {exclude_path}"
    try:
        contents = _regular_file_text(exclude_path) or ""
    except (OSError, ValueError):
        return False, f"Git 제외 파일을 읽을 수 없습니다: {exclude_path}"
    begin, end = GROUP_EXCLUDE_BLOCK
    if contents.count(begin) != contents.count(end.rstrip()) or contents.count(begin) > 1:
        return False, f"Git 제외 블록의 표시가 완전하지 않습니다: {exclude_path}"
    rows = git_worktrees(repo)
    if rows is None:
        return False, "워크트리 목록을 확인할 수 없습니다"
    project_rel = identity["root_rel"]
    for row in rows:
        if not row.get("available"):
            return False, f"워크트리를 확인할 수 없습니다: {row['path']}"
        checkout = os.path.abspath(os.path.join(row["path"], project_rel))
        try:
            path = _project_file_path(checkout, rel)
        except (OSError, ValueError):
            return False, f"설정 경로를 확인할 수 없습니다: {checkout}/{rel}"
        if not os.path.lexists(path):
            continue
        entry = restore.get(checkout, {})
        namespace = "codex" if rel == ".codex/config.toml" else "agy"
        owned = entry.get(namespace, {})
        pending = entry.get("agy_pending") or {}
        agent_pending = _group_pending_agents(pending).get(namespace)
        only_owned = _codex_only_owned_toml if namespace == "codex" else _agy_only_owned_json
        pending_record = agent_pending.get("next", {}).get(rel) if agent_pending else None
        record = pending_record if only_owned(path, pending_record) else owned.get(rel)
        if _agy_git_state(checkout, rel)["tracked"] or not only_owned(path, record):
            return False, f"사용자 파일이 있어 자동으로 숨기지 않습니다: {path}"
    return True, ""


def _agy_git_rule_safe(project_dir, rel, restore):
    return _agy_git_rule_check(project_dir, rel, restore)[0]


def _record_common_dir(project, record):
    """적용 기록이 어느 저장소의 것인가. 저장 당시의 common dir 이 있으면 그것을, 없는 옛 기록은 지금 그 경로의 저장소를 쓴다."""
    return record.get("common_dir") or (git_repository(project) or {}).get("common_dir")


def _write_git_excludes(project_dir, restore, previous_restore=None):
    """같은 git common dir를 쓰는 모든 적용 기록의 합집합으로 표시한 블록을 다시 쓴다. 블록 밖은 그대로 둔다.
    블록 안에 사용자가 직접 넣은 줄은 블록 밖으로 옮겨 지우지 않는다."""
    repo = git_repository(project_dir)
    if not repo:
        return
    lines = set()
    previously_owned = set()
    for old_project, record in (previous_restore if previous_restore is not None else restore).items():
        if _record_common_dir(old_project, record) == repo["common_dir"]:
            previously_owned.update(record.get("excludes", []))
            previously_owned.update(record.get("exclude_dirty_owned", []))
            previously_owned.update(record.get("agy_excludes", []))
            previously_owned.update(record.get("codex_excludes", []))
            for item in _group_pending_agents(record.get("agy_pending")).values():
                previously_owned.update(item.get("next_excludes", []))
    for project, record in restore.items():
        # 옮긴 체크아웃은 옛 경로가 없어도 gitdir 가 있으면 아직 쓰는 줄이다
        alive = os.path.isdir(project) or os.path.isdir(record.get("gitdir") or "")
        if alive and _record_common_dir(project, record) == repo["common_dir"]:
            lines.update(record.get("excludes", []))
            pending = record.get("agy_pending") or {}
            for namespace in ("agy", "codex"):
                owned = record.get(namespace, {})
                agent_pending = _group_pending_agents(pending).get(namespace)
                if agent_pending:
                    owned = agent_pending.get("next", owned)
                for rel in owned:
                    rule = _group_excludes(project, [rel])
                    if rule and rule[0] in record.get(namespace + "_excludes", []) and _agy_git_rule_safe(project, rel, restore):
                        lines.add(rule[0])
    if not lines and not previously_owned:
        return
    path = os.path.join(repo["common_dir"], "info", "exclude")
    # 상위 폴더(info)가 다른 저장소를 가리키는 링크면 그쪽 파일에 쓰게 되므로 막는다
    if os.path.realpath(path) != os.path.join(repo["common_dir"], "info", "exclude"):
        raise ValueError("git exclude path uses a symlink")
    old = _regular_file_text(path) or ""
    begin, end = GROUP_EXCLUDE_BLOCK
    # If a marker is missing or duplicated, avoid consuming any user rules.
    block = re.compile(f"(?ms)^{re.escape(begin)}(.*?)^{re.escape(end.rstrip())}(?:\n|\\Z)")
    if old.count(begin) != old.count(end.rstrip()) or old.count(begin) > 1:
        return  # Preserve a user-edited incomplete block without changing it.
    kept = [line for m in block.finditer(old) for line in m.group(1).splitlines() if line not in previously_owned]
    text = block.sub("", old)
    if kept:
        text += ("" if text.endswith("\n") or not text else "\n") + "".join(line + "\n" for line in kept)
    if lines:
        if text and not text.endswith("\n"):
            text += "\n"
        text += begin + "".join(line + "\n" for line in sorted(lines)) + end
    if text != old:
        _replace_text(path, text)


def _gitdir_id(gitdir):
    st = os.stat(gitdir)
    return [st.st_ino, getattr(st, "st_birthtime", 0)]


def _checkout_identity(project_dir):
    """이 체크아웃을 가려내는 값. 같은 경로나 같은 gitdir 이름을 다른 체크아웃이 다시 쓰는 것과 구별하려고 적용 기록에 함께 남긴다.
    gitdir 는 git worktree move 로 옮겨도 같고, gitdir_id(inode·생성 시각)는 지웠다 다시 만들면 달라진다."""
    repo = git_repository(project_dir)
    out = _git_read(project_dir, "rev-parse", "--absolute-git-dir") if repo else None
    gitdir = local_path(out.removesuffix("\n")) if out else None
    if not gitdir:
        return None
    return {"gitdir": gitdir, "gitdir_id": _gitdir_id(gitdir),
            "common_dir": repo["common_dir"], "root_rel": os.path.relpath(local_path(project_dir), repo["root"])}


def _sync_worktree_records(project_dir):
    """git worktree 로 옮기거나 지운 체크아웃의 적용 기록을 바로잡는다. 옮긴 체크아웃은 옛 경로의 기록을 새 경로로 옮기고,
    지운 체크아웃(같은 저장소의 gitdir 까지 없는 것)은 기록과 info/exclude 줄을 지우며, 같은 경로에 다른 체크아웃이
    들어섰으면 그 경로에 남은 옛 기록을 버린다. 호출하는 쪽이 _group_transaction 을 잡고 있어야 한다."""
    restore_file = SETS_FILE + ".restore"
    restore = read_json(restore_file, {})
    before_restore = copy.deepcopy(restore)
    ident_keys = ("gitdir", "gitdir_id", "common_dir", "root_rel")
    if not any(r.get("gitdir_id") for r in restore.values()):
        return
    here = _checkout_identity(project_dir)
    if not here:
        return
    assigned, changed = read_json(SETS_FILE, {}), False
    own = restore.get(project_dir)
    if own and own.get("gitdir_id") and any(own.get(k) != here[k] for k in ident_keys):
        # Claude 기록은 새 체크아웃에 옮기지 않되, 파일 소유 기록은 승인 복구에 필요하다.
        retained = {k: v for k, v in own.items()
                    if k in ("agy", "codex", "agy_pending") or k.endswith("_excludes")}
        if retained:
            restore[project_dir] = retained
        else:
            restore.pop(project_dir)
        assigned.pop(project_dir, None)
        changed = True
    for old, record in list(restore.items()):
        if old == project_dir or not record.get("gitdir_id") or os.path.isdir(old):
            continue
        if project_dir not in restore and all(record.get(k) == here[k] for k in ident_keys):
            restore[project_dir] = restore.pop(old)                     # git worktree move
            if old in assigned:
                assigned.setdefault(project_dir, assigned.pop(old))
        elif record.get("common_dir") == here["common_dir"] and (
                not os.path.isdir(record["gitdir"]) or _gitdir_id(record["gitdir"]) != record["gitdir_id"]):
            restore.pop(old)                                            # git worktree remove (이름을 다른 체크아웃이 다시 썼어도)
            assigned.pop(old, None)
        else:
            continue
        changed = True
    if changed:
        _require_data_files(restore_file, SETS_FILE)
        # 줄을 먼저 고친다. 뒤의 기록 쓰기가 실패해도 다음 조회가 같은 정리를 다시 시도한다
        _write_git_excludes(project_dir, restore, before_restore)
        write_json(restore_file, restore, ensure_ascii=False, indent=2)
        write_json(SETS_FILE, assigned, ensure_ascii=False, indent=2)


def write_sets(sets):
    try:
        write_json(MODES_FILE, sets, ensure_ascii=False, indent=2)
        return True, ""
    except Exception as e:
        return False, str(e)


def modify_group(action, group, member, kind="plugin", source=None, plugin=None):
    try:
        with _group_transaction():
            return _modify_group(action, group, member, kind, source, plugin=plugin)
    except OSError as e:
        return False, str(e)


def add_group_members(group, members, mode, project):
    """Validate all selected members before writing the group once."""
    if not isinstance(group, str) or not group.strip() or mode not in ("always", "manual") or not isinstance(members, list) or not members:
        return False, "invalid group selection"
    try:
        with _group_transaction():
            _require_data_files(MODES_FILE)
            sets = read_sets()
            if group not in sets:
                return False, "unknown Task Group"
            entry = sets[group]
            plugins, sources, choices = known_plugin_names(), skill_sources(project), skill_candidates()
            seen = set()
            for item in members:
                if not isinstance(item, dict):
                    return False, "invalid member"
                kind, name, source = item.get("kind"), item.get("name"), item.get("source")
                if kind not in ("plugin", "skill") or not isinstance(name, str) or not name or (kind, name) in seen:
                    return False, "invalid member"
                seen.add((kind, name))
                if name in entry["plugins" if kind == "plugin" else "skills"]:
                    return False, "member already exists"
                if kind == "plugin" and (name not in plugins or source):
                    return False, "unknown plugin"
                if kind == "skill" and (name not in sources or (source and source not in choices.get(name, []))):
                    return False, "unknown skill source"
                if source is not None and not isinstance(source, str):
                    return False, "invalid source"
            planned = copy.deepcopy(entry)
            planned["plugins"].extend(item["name"] for item in members if item["kind"] == "plugin")
            whole = _whole_plugin_paths(planned, _loaded_plugin_skills())
            if mode == "manual" and any(local_path(item.get("source") or sources.get(item["name"])) in whole
                                        for item in members if item["kind"] == "skill"):
                return False, "plugin skills switch with their plugin"
            for item in members:
                kind, name, source = item["kind"], item["name"], item.get("source")
                entry["plugins" if kind == "plugin" else "skills"].append(name)
                if kind == "skill":
                    if source:
                        entry.setdefault("sources", {})[name] = source
                    if mode == "manual":
                        entry.setdefault("manual", []).append(name)
            return write_sets(sets)
    except (OSError, ValueError) as error:
        return False, str(error)


def _set_group_instructions(entry, instructions):
    if not isinstance(instructions, str) or any(mark in instructions for mark in (GROUP_INSTRUCTION_START, GROUP_INSTRUCTION_END)):
        raise ValueError("invalid task instructions")
    if instructions.strip():
        entry["instructions"] = instructions
    else:
        entry.pop("instructions", None)


def _set_plugin_skill(sets, action, group, member, kind, plugin):
    """그룹에 담은 플러그인 속 스킬 하나의 설정. 「항상」은 적지 않는다."""
    entry = sets.get(group, {})
    if action not in ("manual", "always", "exclude") or kind != "skill":
        return False, "plugin skills take manual, always or exclude"
    if plugin not in entry.get("plugins", ()):
        return False, "unknown task group member"
    every = entry.get("plugin_skills", {})
    chosen = every.get(plugin, {})
    if member not in chosen and member not in _loaded_plugin_skills().get(plugin, {}):
        return False, "unknown plugin skill"
    if action == "always":
        chosen.pop(member, None)
    else:
        chosen[member] = action
    every[plugin] = chosen
    entry["plugin_skills"] = {p: skills for p, skills in every.items() if skills}
    if not entry["plugin_skills"]:
        del entry["plugin_skills"]
    return write_sets(sets)


def _modify_group(action, group, member, kind, source, *, existing_only=False, plugin=None):
    group = group.strip() if isinstance(group, str) else ""
    if not group:
        return False, "set name required"
    sets = read_sets()
    if existing_only and group not in sets:
        return False, "unknown Task Group"
    if action in ("agy_plugins", "codex_plugins"):
        if group not in sets:
            return False, "unknown Task Group"
        if member is not None and (not isinstance(member, list) or any(not isinstance(x, str) or not x for x in member) or len(set(member)) != len(member)):
            return False, action + " must be null or a list of unique names"
        if action == "codex_plugins" and member is not None and any(x.count("@") != 1 or not all(x.split("@")) or "/" in x or "\\" in x for x in member):
            return False, "Codex plugin IDs must be name@marketplace"
        sets[group][action] = copy.deepcopy(member)
        return write_sets(sets)
    if action == "instructions":
        entry = sets.get(group, {"plugins": [], "skills": []})
        try:
            _set_group_instructions(entry, member)
        except ValueError as e:
            return False, str(e)
        if group in sets or "instructions" in entry:
            sets[group] = entry
        return write_sets(sets)
    if plugin is not None:
        return _set_plugin_skill(sets, action, group, member, kind, plugin)
    key = "skills" if kind == "skill" else "plugins"
    if action == "add" and kind == "plugin" and member not in known_plugin_names():
        return False, "unknown plugin"
    if action == "add" and kind == "skill" and member not in skill_sources(PROJECT_DIR):
        return False, "unknown skill"
    if source and (kind != "skill" or source not in skill_candidates().get(member, [])):
        return False, "unknown skill source"
    if action in ("manual", "always", "exclude"):
        entry = sets.get(group, {})
        if member not in entry.get(key, ()):
            return False, "unknown task group member"
        if action == "manual":
            if kind != "skill":
                return False, "plugins cannot be by name only"
            actual = entry.get("sources", {}).get(member) or skill_sources(PROJECT_DIR).get(member)
            if local_path(actual) in _whole_plugin_paths(entry, _loaded_plugin_skills()):
                return False, "plugin skills switch with their plugin"
            manual = entry.setdefault("manual", [])
            if member not in manual:
                manual.append(member)
            _remove_listed(entry, "excluded", member)
        elif action == "exclude":
            _remove_listed(entry, "manual", member)
            excluded = entry.setdefault("excluded", [])
            if member not in excluded:
                excluded.append(member)
        else:
            _remove_listed(entry, "manual", member)
            _remove_listed(entry, "excluded", member)
        return write_sets(sets)
    if action == "add":
        entry = sets.setdefault(group, {"plugins": [], "skills": []})
        if member not in entry[key]:
            entry[key].append(member)
        if source:
            entry.setdefault("sources", {})[member] = source
        _remove_listed(entry, "excluded", member)
    elif action == "remove":
        entry = sets.get(group)
        if entry and member in entry[key]:
            entry[key].remove(member)
            _remove_listed(entry, "excluded", member)
            if kind == "plugin" and member in entry.get("plugin_skills", {}):
                del entry["plugin_skills"][member]
                if not entry["plugin_skills"]:
                    del entry["plugin_skills"]
            if kind == "skill":
                _remove_listed(entry, "manual", member)
                sources = entry.get("sources", {})
                sources.pop(member, None)
                if not sources:
                    entry.pop("sources", None)
            if not existing_only and not any(entry.values()) and group not in read_json(SETS_FILE, {}).values():
                del sets[group]
    else:
        return False, "unknown action"
    return write_sets(sets)


def _remove_listed(entry, key, member):
    """manual·excluded 목록에서 뺀다. 빈 목록은 남기지 않는다."""
    listed = entry.get(key, [])
    if member in listed:
        listed.remove(member)
        if not listed:
            del entry[key]


def _project_snapshot_skills(project_dir, index, overrides):
    project_roots = {rel for rel, agents in SKILL_ROOTS_PROJECT if {"Codex", "Claude Code"}.intersection(agents)}
    options = {}
    for hit in index.values():
        folder = hit["name"]
        if not _valid_skill_name(folder):
            continue
        # The visibility index merges equal SKILL.md bodies. Their reference
        # files can differ, so a snapshot still distinguishes original folders.
        for rel in sorted(project_roots.intersection(hit["roots"])):
            skill_dir = os.path.join(project_dir, rel, folder)
            path = os.path.join(skill_dir, "SKILL.md")
            source = local_path(skill_dir)
            if not _skill_file_readable(source):
                continue
            value = overrides.get(folder)
            if value == "off":
                continue
            options.setdefault(folder, {})[source] = {
                "source": source,
                "manual": value == "user-invocable-only" or _manual_only(path),
            }
    return {name: list(variants.values()) for name, variants in sorted(options.items())}


def _snapshot_current_members(project_dir, overrides=None):
    """The actual Claude switches saved by the current-switches snapshot."""
    overrides = skill_overrides(project_dir)[0] if overrides is None else overrides
    enabled, _ = plugin_state(project_dir)
    manual, pins = [], {}
    for skill_name, hit in sorted(loose_claude_skills(project_dir).items()):
        value = overrides.get(skill_name)
        if value == "off":
            continue
        skill_path = hit["claude_path"]
        skill_dir = os.path.dirname(skill_path)
        folder = os.path.basename(skill_dir)
        source = local_path(skill_dir)
        if not _valid_skill_name(folder) or not _skill_file_readable(source):
            continue
        pins[folder] = source
        if value == "user-invocable-only" or _manual_only(skill_path):
            manual.append(folder)
    plugins = sorted(p for p in known_plugin_names() if enabled.get(p))
    names = list(pins)
    known = plugin_skills()
    names.extend(f"{plugin}: {name}" for plugin in plugins for name in sorted(known.get(plugin, {})))
    return {"plugins": plugins, "skills": list(pins), "sources": pins, "manual": manual, "shown_skills": names}


def snapshot_group(name, project_dir, *, project_only=False, instructions="", selected_skills=None, require_members=False):
    name = name.strip() if isinstance(name, str) else ""
    if not name:
        return False, "set name required"
    if not local_path(project_dir) or not os.path.isdir(project_dir):
        return False, "project not found"
    try:
        with _group_transaction():
            sets = read_sets()
            if name in sets:
                return False, "Task Group already exists"
            overrides, _ = skill_overrides(project_dir)
            manual, pins = [], {}
            if project_only:
                options = _project_snapshot_skills(project_dir, _skill_root_index(project_dir), overrides)
                if selected_skills is not None and (not isinstance(selected_skills, (list, dict))
                        or any(not isinstance(skill, str) or skill not in options for skill in selected_skills)):
                    return False, "Unknown project skill in selection"
                selected = options if selected_skills is None else dict.fromkeys(selected_skills)
                shown_sources = selected_skills if isinstance(selected_skills, dict) else None
                for folder in selected:
                    variants = options[folder]
                    if len(variants) != 1:
                        return False, f"Different sources for skill: {folder}"
                    source = variants[0]["source"]
                    if shown_sources is not None and shown_sources[folder] != source:
                        return False, f"Skill source changed: {folder}"
                    pins[folder] = source
                    if variants[0]["manual"]:
                        manual.append(folder)
                entry = {"plugins": [], "skills": list(pins), "project_only": True}
            else:
                current = _snapshot_current_members(project_dir, overrides)
                pins, manual = current["sources"], current["manual"]
                entry = {"plugins": current["plugins"], "skills": current["skills"]}
            if require_members and not (entry["skills"] or any(plugin_skills().get(p) for p in entry["plugins"])):
                return False, "No enabled skills"
            if pins:
                entry["sources"] = pins
            if manual:
                entry["manual"] = manual
            _set_group_instructions(entry, instructions)
            sets[name] = entry
            return write_sets(sets)
    except (OSError, ValueError) as e:
        return False, str(e)


def _local_switches(project_dir):
    data = read_json(os.path.join(project_dir, LOCAL_SETTINGS), {})
    return {k: dict(data.get(k)) if isinstance(data.get(k), dict) else {} for k in ("enabledPlugins", "skillOverrides")}


def _group_definition_hash(entry, aliased=None):
    members = {key: sorted(set(entry.get(key, ()))) for key in ("plugins", "skills", "manual")}
    pins = entry.get("sources", {})
    members["sources"] = {name: pins[name] for name in members["skills"] if name in pins}
    members["instructions"] = entry.get("instructions", "").rstrip()
    members["project_only"] = bool(entry.get("project_only"))
    if entry.get("excluded"):   # 없을 때는 넣지 않는다. 이미 적용한 그룹의 해시가 바뀌면 안 된다
        members["excluded"] = sorted(set(entry["excluded"]))
    if entry.get("plugin_skills"):
        members["plugin_skills"] = entry["plugin_skills"]
    if entry.get("agy_plugins") is not None:
        members["agy_plugins"] = sorted(entry["agy_plugins"])
    if entry.get("codex_plugins") is not None:
        members["codex_plugins"] = sorted(entry["codex_plugins"])
    if aliased:     # 내장 이름과 겹쳐 별칭으로 링크하는 스킬. 별칭 도입 전에 적용한 그룹은 다시 적용해야 한다
        members["aliased"] = aliased
    data = json.dumps(members, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _record_group_writes(saved, pre, post):
    """그룹이 이번에 바꾼 키만 {적용 전 값, 그룹이 쓴 값}으로 적는다. 그룹이 쓴 값을 사용자가 바꿨으면 그 키는 사용자 것이다."""
    for section in ("enabledPlugins", "skillOverrides"):
        entries = saved.setdefault(section, {})
        for key in set(pre[section]) | set(post[section]) | set(entries):
            old, new, e = pre[section].get(key), post[section].get(key), entries.get(key)
            if old != new:
                entries[key] = {"before": e["before"] if e and e["wrote"] == old else old, "wrote": new}
            elif e and e["wrote"] != old:
                del entries[key]


def _restore_switches(project_dir, saved):
    """그룹이 쓴 값이 그대로인 키만 적용 전 값으로 되돌린다."""
    data = read_json(os.path.join(project_dir, LOCAL_SETTINGS), {})
    for section in ("enabledPlugins", "skillOverrides"):
        cur = data.get(section) if isinstance(data.get(section), dict) else {}
        for key, e in saved.get(section, {}).items():
            if cur.get(key) != e["wrote"]:
                continue
            if e["before"] is None:
                cur.pop(key, None)
            else:
                cur[key] = e["before"]
        if cur:
            data[section] = cur
        else:
            data.pop(section, None)
    return _write_local(project_dir, data)


def _project_file_path(project_dir, rel):
    if not rel or os.path.isabs(rel) or any(part in ("", ".", "..") for part in rel.split("/")):
        raise ValueError(f"unsafe project file path: {rel}")
    path = os.path.join(project_dir, rel)
    real_project = local_path(project_dir)
    if real_project is None or local_path(path) is None:
        raise ValueError(f"project file path is unavailable: {rel}")
    # 원본을 바꿔야 하는 링크와 특수 파일은 HUD가 덮어쓰지 않는다.
    if os.path.realpath(path) != os.path.join(real_project, rel):
        raise ValueError(f"project file path uses a symlink: {rel}")
    return path


def _regular_file_text(path):
    try:
        mode = os.lstat(path)
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(mode.st_mode) or mode.st_nlink != 1:
        raise ValueError(f"project path is not a single regular file: {os.path.basename(path)}")
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()


def _instruction_block(body):
    if any(mark in body for mark in (GROUP_INSTRUCTION_START, GROUP_INSTRUCTION_END)):
        raise ValueError("task instructions contain Agent HUD's reserved markers")
    return f"\n\n{GROUP_INSTRUCTION_START}\n{body.rstrip()}\n{GROUP_INSTRUCTION_END}\n"


def _without_instruction_block(text, record, rel):
    block = record["block"]
    if text is None or text.count(block) != 1:
        raise ValueError(f"task instructions were changed outside Agent HUD: {rel}")
    return text.replace(block, "", 1)


def _check_project_codex_instructions(project_dir):
    for parent in _codex_project_dirs(project_dir):
        config_path = _project_file_path(parent, ".codex/config.toml")
        if not os.path.lexists(config_path):
            continue
        try:
            import tomllib
        except ImportError as e:
            raise ValueError("Python 3.11 or later is required to check project Codex settings") from e
        with open(config_path, "rb") as f:
            config = tomllib.load(f)
        if any(key in config for key in ("project_doc_fallback_filenames", "project_doc_max_bytes")):
            raise ValueError("project Codex instruction settings need review before applying this Task Group")


def _plan_group_instructions(project_dir, entry, previous):
    if not previous and not entry.get("instructions"):
        return {}, []
    original, base, blocks = {}, {}, {}
    for rel, record in previous.items():
        path = _project_file_path(project_dir, rel)
        original[rel] = _regular_file_text(path)
        base[rel] = _without_instruction_block(original[rel], record, rel)

    def base_text(rel):
        if rel not in original:
            path = _project_file_path(project_dir, rel)
            original[rel] = base[rel] = _regular_file_text(path)
        value = base[rel] or ""
        if GROUP_INSTRUCTION_START in value or GROUP_INSTRUCTION_END in value:
            raise ValueError(f"untracked task instructions: {rel}")
        return value

    shared = entry.get("instructions", "")
    claude = ""
    if shared:
        _check_project_codex_instructions(project_dir)
        config = _codex_config()
        names = _codex_instruction_names(config)
        codex_rel = next((rel for rel in names if os.path.lexists(os.path.join(project_dir, rel))), "AGENTS.md")
        path = _project_file_path(project_dir, codex_rel)
        blocks[codex_rel] = _instruction_block(shared)
        parents = sum(_file_size(p) for p in _codex_instructions(project_dir)
                      if os.path.dirname(p) != project_dir and p not in _codex_global_instructions())
        future = base_text(codex_rel) + blocks[codex_rel]
        if parents + len(future.encode("utf-8")) > _codex_byte_limit(config):
            raise ValueError("Codex instruction byte limit would cut task instructions")
        # Claude can read the file via @import or its AGENTS.md fallback even when it is about to be created.
        real = os.path.realpath(path)
        if real not in session_instructions(project_dir, pending_claude_path=real)["Claude Code"]:
            claude = shared
    if claude:
        path = _project_file_path(project_dir, CLAUDE_GROUP_RULE)
        if _claude_excluded(path, claude_md_excludes(project_dir)):
            raise ValueError("Claude Code excludes the Task Group rule file")
        if base_text(CLAUDE_GROUP_RULE) and re.search(r"^paths\s*:", _frontmatter_text(path), re.M):
            raise ValueError("Claude Code Task Group rule file is restricted to paths")
        blocks[CLAUDE_GROUP_RULE] = _instruction_block(claude)

    changes, records = [], {}
    for rel in dict.fromkeys((*previous, *blocks)):
        before = original[rel]
        created = previous[rel]["created"] if rel in previous else before is None
        block = blocks.get(rel)
        after = base[rel] or ""
        if block:
            after += block
            records[rel] = {"block": block, "created": created}
        elif created and not after:
            after = None
        if before != after:
            changes.append((_project_file_path(project_dir, rel), before, after))
    return records, changes


def _replace_text(path, text, *, new_mode=None):
    if text is None:
        os.unlink(path)
        return
    parent = os.path.dirname(path)
    os.makedirs(parent, exist_ok=True)
    mode = stat.S_IMODE(os.stat(path).st_mode) if os.path.exists(path) else None
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=parent, delete=False) as f:
        tmp = f.name
        try:
            if mode is None and new_mode is not None:
                # Ask the OS to apply umask without changing this multithreaded process's umask.
                probe = tmp + ".mode"
                fd = os.open(probe, os.O_CREAT | os.O_EXCL | os.O_WRONLY, new_mode)
                try:
                    mode = stat.S_IMODE(os.fstat(fd).st_mode)
                finally:
                    os.close(fd)
                    os.unlink(probe)
            if mode is None:
                mode = 0o600
            os.fchmod(f.fileno(), mode)
            f.write(text)
            f.close()
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)


def _write_group_instructions(changes):
    written = []
    try:
        for path, before, after in changes:
            if _regular_file_text(path) != before:
                raise ValueError(f"task instruction file changed during apply: {os.path.basename(path)}")
            _replace_text(path, after)
            written.append((path, before, after))
    except (OSError, ValueError):
        for path, before, after in reversed(written):
            if _regular_file_text(path) == after:
                _replace_text(path, before)
        raise


def _check_group_skill_links(project_dir, entry, saved, sources, dirs):
    """충돌이 이미 보이는 경우 지침과 링크를 바꾸기 전에 알린다."""
    links = saved.get("links", {})
    for name in _included(entry, "skills"):
        src = entry.get("sources", {}).get(name) or sources.get(name)
        if not _valid_skill_name(name) or not src or not _skill_file_readable(src):
            raise ValueError(f"{name}: skill source is missing or unreadable")
        # 나눠 켜는 플러그인의 스킬은 링크로만 읽히는데, 같은 이름의 개인 스킬이 있으면 그쪽이 이긴다
        personal = os.path.join(CLAUDE_DIR, "skills", name, "SKILL.md")
        if name in entry.get("needed", ()) and os.path.isfile(personal) and not _same_skill_file(
                personal, os.path.join(src, "SKILL.md")):
            raise ValueError(f"{name}: hidden by your personal skill of the same name in ~/.claude/skills")
        rels = [".claude/skills"] if name in entry.get("expanded", ()) else dirs
        for folder in dict.fromkeys(_skill_dir(project_dir, d) for d in rels):
            path = _link_path(project_dir, folder, name)
            state = _skill_path_state(project_dir, folder, name, src)
            if state == "blocked":
                raise ValueError(f"{name}: skill directory is linked or inaccessible")
            if state in ("broken", "conflict") and (
                    not os.path.islink(path) or os.readlink(path) != links.get(f"{folder}/{name}")):
                raise ValueError(f"{name}: an existing link has a different source")
            if state == "occupied" and (entry.get("project_only") or not _same_skill_file(
                    os.path.join(path, "SKILL.md"), os.path.join(src, "SKILL.md"))):
                raise ValueError(f"{name}: a different folder with this name is already in the project")


def _group_link_snapshot(project_dir, names):
    result = {}
    for d in GROUP_LINK_DIRS:
        # 전체 디렉터리가 연결된 경우에는 어느 쪽 링크를 만졌는지 알 수 없다.
        if local_path(os.path.join(project_dir, d)) != os.path.join(local_path(project_dir) or "", d):
            continue
        for name in names:
            if not _valid_skill_name(name):
                continue
            path = _link_path(project_dir, d, name)
            if os.path.islink(path):
                result[path] = os.readlink(path)
            elif not os.path.lexists(path):
                result[path] = None
    return result


def _rollback_group_files(project_dir, before_links, after_links, before_switches, instruction_changes):
    errors = []
    for path, before in before_links.items():
        if path not in after_links or before == after_links[path]:
            continue
        try:
            if after_links[path] is not None:
                if not os.path.islink(path) or os.readlink(path) != after_links[path]:
                    raise ValueError("skill link changed during rollback")
                os.unlink(path)
            if before is not None:
                os.symlink(before, path)
        except (OSError, ValueError) as e:
            errors.append(str(e))
    switch_changes = {}
    _record_group_writes(switch_changes, before_switches, _local_switches(project_dir))
    if any(switch_changes.values()):
        ok, error = _restore_switches(project_dir, switch_changes)
        if not ok:
            errors.append(error)
    try:
        _write_group_instructions([(p, after, before) for p, before, after in reversed(instruction_changes)])
    except (OSError, ValueError) as e:
        errors.append(str(e))
    return errors


def assign_set(name, project_dir):
    try:
        with _group_transaction():
            return _assign_set(name, project_dir)
    except OSError as e:
        return False, str(e)


# This engine is deliberately independent of _assign_set until the group UI can
# collect an inventory and explicit approvals. Inventory is measured by the caller.
AGY_EXCLUDE_FILES = {"skills": ".agents/skills.json", "plugins": ".agents/plugins.json"}
AGY_ABSENT = {"absent": True}


def _agy_skill_digest(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def _agy_skill_inventory(project_dir):
    """Discover name-excludable agy skill sources using the common root scanner.

    Each root is scanned independently so a same-name lower-priority source is
    not lost. Runtime names come from SKILL.md, rather than the folder name.
    The CLI global root is returned separately: ACP tests showed that
    skills.json name exclusions do not hide it from the model. Plugin roots
    need separate discovery before this inventory is used for a full plan.
    """
    roots = [
        (os.path.join(project_dir, ".agents", "skills"), True, project_dir),
        (os.path.join(HOME, ".agents", "skills"), True, None),
        (os.path.join(HOME, ".gemini", "config", "skills"), True, None),
        (os.path.join(HOME, ".gemini", "antigravity-cli", "builtin", "skills"), True, None),
        (os.path.join(HOME, ".gemini", "antigravity-cli", "skills"), False, None),
    ]
    result = {"excludable": [], "unsupported": []}
    for root, excludable, workdir in roots:
        found = {}
        _scan_skill_root(root, root, ["Antigravity"], found, workdir=workdir)
        for row in found.values():
            if "Antigravity" not in row["agents"]:
                continue
            name, _ = _frontmatter(row["path"])
            result["excludable" if excludable else "unsupported"].append({
                "name": name, "path": os.path.realpath(os.path.dirname(row["path"])),
                "discovery_path": os.path.abspath(os.path.dirname(row["path"])),
                "skill_file": os.path.realpath(row["path"]),
                "fingerprint": _agy_skill_digest(row["path"]),
            })
    for values in result.values():
        values.sort(key=lambda item: (item["name"], item["path"]))
    return result


def _agy_plugin_inventory(project_dir):
    """Discover plugins at agy's normal project and user customization roots."""
    roots = [os.path.join(project_dir, ".agents", "plugins"),
             os.path.join(HOME, ".agents", "plugins"),
             os.path.join(HOME, ".gemini", "config", "plugins"),
             os.path.join(HOME, ".gemini", "antigravity-cli", "plugins")]
    config_path = os.path.join(HOME, ".gemini", "config", "config.json")
    text = _regular_file_text(config_path)
    try:
        config = json.loads(text) if text is not None else {}
    except ValueError as exc:
        raise ValueError(f"{config_path}: invalid global plugin state") from exc
    if not isinstance(config, dict) or not isinstance(config.get("plugins", {}), dict):
        raise ValueError(f"{config_path}: invalid global plugin state")
    state = config.get("plugins", {})
    plugins = []
    for root in roots:
        if not local_path(root):
            continue
        for name in sorted(os.listdir(root)) if os.path.isdir(root) else []:
            directory = os.path.join(root, name)
            if not local_path(directory):
                continue
            manifest = next((os.path.join(directory, rel) for rel in ("plugin.json", ".antigravity-plugin/plugin.json", ".gemini-plugin/plugin.json")
                             if local_path(os.path.join(directory, rel)) and os.path.isfile(os.path.join(directory, rel))), None)
            if not manifest:
                continue
            try:
                with open(manifest, encoding="utf-8") as f:
                    metadata = json.load(f)
                if not isinstance(metadata, dict):
                    continue
                preference = state.get(name)
                enabled = preference.get("enabled") if isinstance(preference, dict) else None
                disabled = enabled is False or (enabled is not True and metadata.get("disabled") is True)
                evidence = {"manifest": _agy_skill_digest(manifest)}
                skill_root = os.path.join(directory, "skills")
                found = {}
                if local_path(skill_root):
                    _scan_skill_root(skill_root, skill_root, ["Antigravity"], found)
                skills = []
                for hit in found.values():
                    runtime = _frontmatter(hit["path"])[0]
                    skills.append({"name": runtime, "path": os.path.realpath(hit["path"])})
                    evidence["skill:" + runtime] = _agy_skill_digest(hit["path"])
                rule_root = os.path.join(directory, "rules")
                for base, _, files in os.walk(rule_root) if local_path(rule_root) else []:
                    for item in sorted(files):
                        path = os.path.join(base, item)
                        if local_path(path) and os.path.isfile(path):
                            evidence["rule:" + os.path.relpath(path, rule_root)] = _agy_skill_digest(path)
                plugins.append({"name": name, "path": os.path.realpath(directory), "disabled": disabled,
                                "skills": sorted(skills, key=lambda item: (item["name"], item["path"])),
                                "evidence": evidence})
            except (OSError, ValueError, TypeError):
                raise ValueError(f"{directory}: plugin metadata is unreadable")
    return sorted(plugins, key=lambda item: (item["name"], item["path"]))


def _agy_plugin_discovery_warnings(project_dir):
    """Do not claim a complete inventory when configs add or inherit paths."""
    warnings = []
    for path in (os.path.join(project_dir, ".agents", "plugins.json"),
                 os.path.join(HOME, ".agents", "plugins.json"),
                 os.path.join(HOME, ".gemini", "config", "plugins.json")):
        try:
            text = _regular_file_text(path)
            data = _agy_json_object(text, path)
            if data.get("entries") or data.get("inherits"):
                warnings.append(f"{path}: custom plugin paths require discovery")
        except (OSError, ValueError) as exc:
            warnings.append(f"{path}: {exc}")
    return warnings


def _agy_json_object(text, path):
    def unique(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError(f"{path}: duplicate JSON key {key}")
            obj[key] = value
        return obj
    if text is None:
        return {}
    try:
        data = json.loads(text, object_pairs_hook=unique)
    except (ValueError, TypeError) as e:
        raise ValueError(f"{path}: invalid JSON: {e}") from e
    if not isinstance(data, dict):
        raise ValueError(f"{path}: JSON root must be an object")
    if "exclude" in data and (not isinstance(data["exclude"], list) or
                              any(not isinstance(x, str) for x in data["exclude"])):
        raise ValueError(f"{path}: exclude must be an array of strings")
    values = data.get("exclude", [])
    if len(set(values)) != len(values):
        raise ValueError(f"{path}: duplicate exclude values")
    return data


def _agy_restore_read():
    path = SETS_FILE + ".restore"
    text = _regular_file_text(path)
    data = _agy_json_object(text, path)
    return data


def _agy_git_state(project_dir, rel):
    repo = git_repository(project_dir)
    if not repo:
        return {"tracked": False, "status": None, "repository": None}
    root_rel = os.path.relpath(os.path.join(local_path(project_dir), rel), repo["root"])
    tracked = _git_read(repo["root"], "ls-files", "--error-unmatch", "--", root_rel) is not None
    status = _git_read(repo["root"], "status", "--porcelain=v1", "--untracked-files=all", "--", root_rel)
    if status is None:
        raise ValueError(f"{rel}: cannot read Git status")
    return {"tracked": tracked, "status": status, "repository": repo}


def _codex_toml_plan(project_dir, desired, *, allow_pending=False):
    """Read-only Codex plan in the existing group write/restore contract.

    desired maps JSON-encoded semantic key paths to booleans. The caller is
    responsible for choosing installed plugins and protecting user-off values.
    """
    import tomllib
    project_dir = os.path.abspath(project_dir)
    if not os.path.isdir(project_dir) or not local_path(project_dir) or not isinstance(desired, dict):
        raise ValueError("invalid checkout or Codex selection")
    restore = _agy_restore_read()
    saved = restore.get(project_dir, {}).get("codex", {})
    if restore.get(project_dir, {}).get("agy_pending") and not allow_pending:
        raise ValueError("recovery required before another apply")
    identity = _checkout_identity(project_dir)
    if any("identity" in rec and rec["identity"] != identity for rec in saved.values()):
        raise ValueError("checkout identity changed; recovery required")
    rel = ".codex/config.toml"
    prior = saved.get(rel, {})
    try:
        target = _project_file_path(project_dir, rel)
        before = _regular_file_text(target)
        try:
            data = tomllib.loads(before or "")
        except ValueError as exc:
            raise ValueError(f"{rel}: invalid TOML: {exc}") from exc
        for section in ("plugins", "skills"):
            if section in data and not isinstance(data[section], dict):
                raise ValueError(f"{rel}: {section} must be a table")
        for plugin, setting in data.get("plugins", {}).items():
            if not isinstance(setting, dict) or ("enabled" in setting and not isinstance(setting["enabled"], bool)):
                raise ValueError(f"{rel}: plugins.{plugin}.enabled must be a boolean in a table")
        bundled = data.get("skills", {}).get("bundled")
        if bundled is not None and (not isinstance(bundled, dict) or ("enabled" in bundled and not isinstance(bundled["enabled"], bool))):
            raise ValueError(f"{rel}: skills.bundled.enabled must be a boolean in a table")
        owned = copy.deepcopy(prior.get("owned", {}))
        if not isinstance(owned, dict):
            raise ValueError(f"{rel}: invalid ownership record")

        def parse_key(encoded):
            try:
                key = json.loads(encoded)
            except (TypeError, ValueError) as exc:
                raise ValueError("invalid Codex key path") from exc
            if not isinstance(key, list) or not all(isinstance(part, str) and part for part in key):
                raise ValueError("invalid Codex key path")
            if not (key == ["skills", "bundled", "enabled"] or
                    len(key) == 3 and key[0] == "plugins" and key[2] == "enabled" and "@" in key[1]):
                raise ValueError("unsupported Codex key path")
            return tuple(key)

        def value_at(document, key):
            node = document
            for component in key:
                if not isinstance(node, dict):
                    raise ValueError(f"{rel}: TOML path is not a table")
                if component not in node:
                    return AGY_ABSENT
                node = node[component]
            if not isinstance(node, bool):
                raise ValueError(f"{rel}: enabled must be a boolean")
            return node

        if any(not isinstance(value, bool) for value in desired.values()):
            raise ValueError("Codex desired values must be booleans")
        keys = {encoded: parse_key(encoded) for encoded in set(desired) | set(owned)}
        if len(set(keys.values())) != len(keys):
            raise ValueError("duplicate Codex semantic key")
        result = before or ""
        next_owned = {}
        changes, satisfied = [], []
        for encoded in sorted(keys):
            key = keys[encoded]
            old_record = owned.get(encoded)
            current = value_at(data, key)
            if old_record is not None and (not isinstance(old_record, dict) or "before" not in old_record or
                                           not isinstance(old_record.get("wrote"), bool)):
                raise ValueError(f"{rel}: invalid ownership record")
            wanted = desired.get(encoded, AGY_ABSENT)
            if wanted == AGY_ABSENT:
                if old_record and current == old_record["wrote"]:
                    restored = old_record["before"]
                    if restored != AGY_ABSENT and not isinstance(restored, bool):
                        raise ValueError(f"{rel}: invalid original value")
                    result = _codex_toml_patch(result, key, restored)
                    changes.append({"key": key, "before": current, "after": restored})
                continue
            if current == wanted:
                satisfied.append({"key": key, "value": current})
                if old_record and current == old_record["wrote"]:
                    next_owned[encoded] = old_record
                continue
            result = _codex_toml_patch(result, key, wanted)
            initial = old_record["before"] if old_record and current == old_record["wrote"] else current
            next_owned[encoded] = {"before": initial, "wrote": wanted}
            changes.append({"key": key, "before": current, "after": wanted})
        original = prior.get("original_text", before)
        if prior and before != prior.get("last_written_text"):
            original = None
        file_created = prior.get("file_created", before is None)
        if not next_owned and file_created and not result.strip():
            after = None
        elif not next_owned and isinstance(original, str) and before == prior.get("last_written_text") and tomllib.loads(result) == tomllib.loads(original):
            after = original
        elif before is None and not result:
            after = None
        else:
            after = result
        git = _agy_git_state(project_dir, rel)
        rules = _group_excludes(project_dir, [rel]) if git["repository"] else []
        if rules and (before is not None or next_owned):
            git_safe, git_reason = _agy_git_rule_check(project_dir, rel, restore)
        else:
            git_safe, git_reason = False, "" if rules else "Git 저장소가 아닙니다"
        eligible = bool(rules and file_created and next_owned and not git["tracked"] and git_safe)
        git_exclude = rules[0] if eligible else None
        record = {"path": rel, "key": "toml", "owned": next_owned, "identity": identity,
                  "original_text": original, "last_written_text": after, "file_created": file_created}
        item = {"path": rel, "before": before, "after": after, "current": changes, "value": changes,
                "added": [], "already": satisfied, "reasons": [], "blocked": None, "git": git,
                "created": before is None and after is not None, "git_exclude": git_exclude,
                "git_exclude_note": "공용 Git 제외는 다른 워크트리에도 적용됩니다" if git_exclude else (git_reason or "미추적 파일을 자동으로 숨기지 않습니다"),
                "warning": "팀이 커밋하는 파일 · 이번 변경이 Git diff에 나타납니다" if git["tracked"] and before != after else "",
                "approval_required": before != after, "tracked_approval_required": git["tracked"] and before != after,
                "record": record}
    except (OSError, ValueError, TypeError) as exc:
        item = {"path": rel, "blocked": str(exc), "approval_required": False}
    return {"engine": "codex", "project": project_dir, "identity": identity,
            "desired": copy.deepcopy(desired), "previous": copy.deepcopy(saved), "files": [item]}


def _codex_group_preview(project_dir, name, approved_enable=(), *, allow_pending=False):
    """Inspect only locally confirmed Codex plugins and bundled skills."""
    import tomllib
    project_dir = os.path.abspath(project_dir)
    repo = git_repository(project_dir)
    boundary = os.path.realpath(repo['root']) if repo else os.path.realpath(project_dir)
    parent = os.path.dirname(os.path.realpath(project_dir))
    ancestors = []
    while parent != os.path.dirname(parent) and os.path.commonpath([boundary, parent]) == boundary:
        candidate = os.path.join(parent, '.codex', 'config.toml')
        if os.path.isfile(candidate):
            ancestors.append(candidate)
        if parent == boundary:
            break
        parent = os.path.dirname(parent)
    entries = read_sets()
    if name and name not in entries:
        raise ValueError("unknown set")
    entry = entries.get(name, {})
    selection = entry.get("codex_plugins") if name else []
    if not isinstance(approved_enable, (list, tuple)) or any(not isinstance(x, str) for x in approved_enable):
        raise ValueError("invalid explicitly enabled Codex plugins")
    home = os.environ.get("CODEX_HOME") or os.path.join(HOME, ".codex")
    config_path = os.path.join(home, "config.toml")
    warnings = []
    user_digest = None
    try:
        with open(config_path, "rb") as source:
            user_bytes = source.read()
        user_digest = hashlib.sha256(user_bytes).hexdigest()
        user = tomllib.loads(user_bytes.decode("utf-8"))
    except FileNotFoundError:
        user = {}
    except (OSError, ValueError, UnicodeError) as exc:
        user = {}
        warnings.append(f"{config_path}: {exc}")
    user_plugins = user.get("plugins", {})
    if not isinstance(user_plugins, dict):
        warnings.append(f"{config_path}: plugins must be a table")
        user_plugins = {}
    user_skills = user.get("skills", {})
    user_bundled = user_skills.get("bundled", {}) if isinstance(user_skills, dict) else None
    if not isinstance(user_bundled, dict) or ("enabled" in user_bundled and not isinstance(user_bundled["enabled"], bool)):
        warnings.append(f"{config_path}: skills.bundled.enabled must be a boolean in a table")
        user_bundled = {}
    try:
        project_text = _regular_file_text(_project_file_path(project_dir, ".codex/config.toml"))
        project_config = tomllib.loads(project_text or "")
    except (OSError, ValueError):
        project_config = {}
    trust = _codex_project_trust(project_dir, user)
    cache = os.path.join(home, "plugins", "cache")
    supported, unsupported, candidates = [], [], []
    for market in sorted(os.listdir(cache)) if os.path.isdir(cache) and not os.path.islink(cache) else ():
        market_path = os.path.join(cache, market)
        if not os.path.isdir(market_path) or os.path.islink(market_path):
            continue
        for plugin in sorted(os.listdir(market_path)):
            base = os.path.join(market_path, plugin)
            if not os.path.isdir(base) or os.path.islink(base) or "@" in market or "@" in plugin:
                continue
            identifier = plugin + "@" + market
            remote = os.path.lexists(os.path.join(base, ".codex-remote-plugin-install.json"))
            versions = [os.path.join(base, v) for v in os.listdir(base)
                        if os.path.isdir(os.path.join(base, v)) and not os.path.islink(os.path.join(base, v))]
            configured = identifier in user_plugins and isinstance(user_plugins[identifier], dict)
            enabled = user_plugins.get(identifier, {}).get("enabled") if configured else None
            try:
                project_enabled = project_config.get("plugins", {}).get(identifier, {}).get("enabled")
            except AttributeError:
                project_enabled = None
            valid_enabled = enabled is None or isinstance(enabled, bool)
            reason = "remote plugin unverified" if remote else "installation not confirmed" if not configured else "multiple or missing cached versions" if len(versions) != 1 else "invalid user enabled value" if not valid_enabled else ""
            manifest = os.path.join(versions[0], ".codex-plugin", "plugin.json") if len(versions) == 1 else ""
            manifest_digest = None
            if not reason:
                try:
                    raw = _regular_file_text(manifest)
                    metadata = json.loads(raw) if raw is not None else None
                    if not isinstance(metadata, dict) or not isinstance(metadata.get("name"), str) or not metadata["name"]:
                        raise ValueError("invalid plugin manifest")
                    manifest_digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
                except (OSError, ValueError) as exc:
                    reason = "unverified plugin manifest: " + str(exc)
            candidates.append({"id": identifier, "path": base, "user_enabled": enabled, "reason": reason,
                               "project_enabled": project_enabled, "manifest_digest": manifest_digest})
            (unsupported if reason else supported).append(identifier)
    bundled = os.path.join(home, "skills", ".system")
    found = {}
    if os.path.isdir(bundled) and not os.path.islink(bundled):
        _scan_skill_root(bundled, bundled, ["Codex"], found)
    builtin = [{"name": _frontmatter(item["path"])[0], "path": os.path.realpath(os.path.dirname(item["path"])),
                "fingerprint": _agy_skill_digest(item["path"])}
               for item in found.values() if "Codex" in item["agents"]]
    flat = _expand_group(project_dir, entry)
    sources = skill_sources(project_dir)
    selected_builtin = []
    for item in builtin:
        for member in flat["skills"]:
            source = flat["sources"].get(member) or sources.get(member)
            if member == item["name"] and (not source or os.path.realpath(source) == item["path"]):
                selected_builtin.append(item["name"])
    desired, protected = {}, []
    accepted = set(approved_enable)
    if accepted - set(selection or ()) or accepted - set(supported):
        raise ValueError("explicit approval must name a selected supported Codex plugin")
    if name and selection is not None:
        for candidate in candidates:
            identifier = candidate["id"]
            if identifier not in supported:
                continue
            selected = identifier in selection
            if selected and candidate["user_enabled"] is False and identifier not in accepted:
                protected.append(identifier)
                continue
            if selected and candidate["user_enabled"] is True:
                continue
            if not selected and candidate["user_enabled"] is False:
                # An existing project true is handled by the file plan below.
                try:
                    project_value = project_config.get("plugins", {}).get(identifier, {}).get("enabled")
                except AttributeError:
                    project_value = None
                if project_value is not True:
                    continue
            desired[json.dumps(["plugins", identifier, "enabled"])] = selected
    try:
        project_bundled = project_config.get("skills", {}).get("bundled", {}).get("enabled")
    except AttributeError:
        project_bundled = None
    user_bundled_off = user_bundled.get("enabled") is False
    if name and builtin and not selected_builtin and not (user_bundled_off and project_bundled is not True):
        desired[json.dumps(["skills", "bundled", "enabled"])] = False
    plan = _codex_toml_plan(project_dir, desired, allow_pending=allow_pending)
    discovered_ids = {candidate["id"] for candidate in candidates}
    missing_ids = sorted(set(selection or ()) - discovered_ids)
    builtin_status = "available" if os.path.isdir(bundled) and not os.path.islink(bundled) else "unknown"
    if builtin_status == "unknown":
        warnings.append(f"{bundled}: bundled skills not yet available for inspection")
    result = {"project": project_dir, "group_name": name, "definition": entry,
              "trust": trust, "selection": selection, "protected": sorted(protected), "approved_enable": sorted(accepted), "user_config_digest": user_digest,
              "inventory": {"supported": sorted(supported), "unsupported": sorted(unsupported), "not_found": missing_ids, "candidates": candidates,
                            "other_effects": "plugin app and MCP effects unverified"},
              "builtin": {"candidates": builtin, "selected": sorted(set(selected_builtin)), "user_disabled": user_bundled_off,
                          "project_enabled": project_bundled, "status": builtin_status},
              "warnings": warnings, "ancestor_configs": ancestors, "plan": plan}
    raw = json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    result["fingerprint"] = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return result


def _agy_exclude_plan(project_dir, group, inventory, kinds=None):
    """Read-only plan; inventory maps skills/plugins to measured runtime names.

    group has included `skills`, explicit `agy_plugins`, and optional
    `ambiguous_skills`; callers must resolve source identity before supplying it.
    None for agy_plugins means the existing group has no agy selection.
    """
    project_dir = os.path.abspath(project_dir)
    if not os.path.isdir(project_dir) or not local_path(project_dir):
        raise ValueError("checkout is missing or unavailable")
    if not isinstance(group, dict) or not isinstance(inventory, dict):
        raise ValueError("group and inventory must be objects")
    restore = _agy_restore_read()
    saved = restore.get(project_dir, {}).get("agy", {})
    if restore.get(project_dir, {}).get("agy_pending"):
        raise ValueError("recovery required before another apply")
    identity = _checkout_identity(project_dir)
    if any("identity" in rec and rec["identity"] != identity for rec in saved.values()):
        raise ValueError("checkout identity changed; recovery required")
    kinds = list(AGY_EXCLUDE_FILES) if kinds is None else list(kinds)
    if any(kind not in AGY_EXCLUDE_FILES for kind in kinds) or len(set(kinds)) != len(kinds):
        raise ValueError("invalid Antigravity target kinds")
    files = []
    for kind in kinds:
        rel = AGY_EXCLUDE_FILES[kind]
        try:
            path = _project_file_path(project_dir, rel)
            before = _regular_file_text(path)
            data = _agy_json_object(before, rel)
            previous = saved.get(rel, {})
            owned = list(previous.get("owned", []))
            if any(not isinstance(x, str) for x in owned) or len(set(owned)) != len(owned):
                raise ValueError(f"{rel}: invalid ownership record")
            values = list(data.get("exclude", []))
            selection = group.get("skills", []) if kind == "skills" else group.get("agy_plugins")
            candidates = inventory.get(kind, [])
            if not isinstance(candidates, list) or any(not isinstance(x, str) for x in candidates):
                raise ValueError(f"{rel}: invalid inventory")
            if selection is not None and (not isinstance(selection, list) or any(not isinstance(x, str) for x in selection)):
                raise ValueError(f"{rel}: invalid group selection")
            ambiguous = set(group.get("ambiguous_skills", [])) if kind == "skills" else set()
            wanted = set(selection or [])
            targets = set(candidates) - wanted - ambiguous if selection is not None else set()
            paths_by_name = inventory.get("skill_paths" if kind == "skills" else "plugin_paths", {})
            user_paths = [rule for rule in values if rule not in owned and "/" in rule]
            covered_paths = {name for name in targets if paths_by_name.get(name) and
                             all(any(_agy_path_rule_matches(path, rule) for rule in user_paths) for path in paths_by_name[name])}
            targets -= covered_paths
            reasons = [f"{x}: same name has group and outside sources" for x in sorted(ambiguous & set(candidates))]
            if selection is None:
                reasons.append("explicit Antigravity plugin selection required")
            reasons += [f"{x}: excluded by user" for x in sorted(((wanted | targets) & set(values) - set(owned)) | covered_paths)]
            if kind == "plugins":
                reasons += [f"{x}: disabled globally" for x in sorted(set(inventory.get("disabled_plugins", [])))]
            # HUD-owned names no longer needed are removed, even on group changes.
            keep_owned = [x for x in owned if x in values and x in targets]
            out = [x for x in values if x not in owned or x in targets]
            already = sorted((targets & set(out)) | covered_paths)
            added = sorted(targets - set(out))
            out.extend(added)
            new_owned = keep_owned + added
            key_created = previous.get("key_created", "exclude" not in data)
            file_created = previous.get("file_created", before is None)
            dir_created = previous.get("dir_created", before is None and not os.path.lexists(os.path.join(project_dir, ".agents")))
            if out:
                data["exclude"] = out
            elif key_created:
                data.pop("exclude", None)
            elif "exclude" in data:
                data["exclude"] = []
            after = None if file_created and not data and not new_owned else (
                json.dumps(data, ensure_ascii=False, indent=2) + "\n" if before is None or out != values or
                ("exclude" in data) != ("exclude" in _agy_json_object(before, rel)) else before)
            if before is None and not out:
                after = None
            original_text = previous.get("original_text", before)
            if previous and before != previous.get("last_written_text"):
                original_text = None
            if (not new_owned and isinstance(original_text, str)
                    and before == previous.get("last_written_text")
                    and data == _agy_json_object(original_text, rel)):
                after = original_text
            state = _agy_git_state(project_dir, rel)
            rules = _group_excludes(project_dir, [rel]) if state["repository"] else []
            # An absent file with nothing to exclude cannot add an ignore rule.
            # Avoid enumerating every worktree for that no-op preview.
            if rules and (before is not None or new_owned):
                git_safe, git_reason = _agy_git_rule_check(project_dir, rel, restore)
            else:
                git_safe, git_reason = False, "" if rules else "Git 저장소가 아닙니다"
            eligible = bool(rules and file_created and new_owned and not state["tracked"] and
                            set(data) == {"exclude"} and data["exclude"] == new_owned and git_safe)
            git_exclude = rules[0] if eligible else None
            files.append({"path": rel, "before": before, "after": after, "current": values,
                          "value": out, "added": added, "already": already, "reasons": reasons,
                          "blocked": None, "git": state, "created": before is None and after is not None, "git_exclude": git_exclude,
                          "git_exclude_note": "공용 Git 제외는 다른 워크트리에도 적용됩니다" if git_exclude else (git_reason or "미추적 파일을 자동으로 숨기지 않습니다"),
                          "approval_required": before != after,
                          "tracked_approval_required": state["tracked"] and before != after,
                          "warning": "팀이 커밋하는 파일 · 이번 변경이 Git diff에 나타납니다" if state["tracked"] and before != after else "",
                          "record": {"path": rel, "key": "exclude",
                                     "before": previous.get("before", AGY_ABSENT if before is None or "exclude" not in _agy_json_object(before, rel) else values),
                                     "wrote": out, "owned": new_owned, "key_created": key_created,
                                     "file_created": file_created, "dir_created": dir_created, "identity": identity,
                                     "original_text": original_text, "last_written_text": after}})
        except (OSError, ValueError) as e:
            files.append({"path": rel, "blocked": str(e), "approval_required": False})
    return {"project": project_dir, "identity": identity, "group": copy.deepcopy(group),
            "inventory": copy.deepcopy(inventory), "previous": copy.deepcopy(saved), "files": files, "kinds": kinds}


def _agy_group_preview(project_dir, name, approved_enable=()):
    """Build a read-only plan using current group definition and skill sources."""
    project_dir = os.path.abspath(project_dir)
    if _group_identity_changes(project_dir, _agy_restore_read().get(project_dir, {})):
        raise ValueError("checkout identity changed; recovery required")
    groups = read_sets()
    if name and name not in groups:
        raise ValueError("unknown set")
    entry = groups.get(name, {})
    flat = _expand_group(project_dir, entry)
    discovered = _agy_skill_inventory(project_dir)
    sources = skill_sources(project_dir)
    selected, selected_fingerprints = {}, {}
    for member in flat["skills"]:
        if member in flat["expanded"]:
            continue
        source = flat["sources"].get(member) or sources.get(member)
        md = os.path.join(source, "SKILL.md") if source else None
        runtime = _frontmatter(md)[0] if md and os.path.isfile(md) else member
        selected[runtime] = os.path.realpath(source) if source else None
        selected_fingerprints[runtime] = _agy_skill_digest(md) if md and os.path.isfile(md) else None
    candidates = discovered["excludable"]
    conflicts = []
    for runtime, source in sorted(selected.items()):
        paths = sorted({item["path"] for item in candidates if item["name"] == runtime})
        if source and any(not _same_skill_file(os.path.join(path, "SKILL.md"), os.path.join(source, "SKILL.md")) for path in paths):
            conflicts.append({"name": runtime, "selected": source, "sources": paths})
    warnings = _agy_plugin_discovery_warnings(project_dir)
    try:
        plugins = _agy_plugin_inventory(project_dir)
    except (OSError, ValueError) as exc:
        plugins = []
        warnings.append(str(exc))
    selection = entry.get("agy_plugins") if name else []
    group = {"skills": sorted(selected), "ambiguous_skills": [item["name"] for item in conflicts],
             "agy_plugins": selection}
    inventory = {"skills": sorted({item["name"] for item in candidates}) if name else [],
                 "plugins": sorted({item["name"] for item in plugins if not item["disabled"]}) if name else [],
                 "skill_paths": {key: sorted({item["path"] for item in candidates if item["name"] == key})
                                 for key in {item["name"] for item in candidates}},
                 "plugin_paths": {key: sorted({item["path"] for item in plugins if item["name"] == key and not item["disabled"]})
                                  for key in {item["name"] for item in plugins}},
                 "disabled_plugins": sorted({item["name"] for item in plugins if item["disabled"]})}
    previous = _agy_restore_read().get(project_dir, {}).get("agy", {})
    manage_plugins = (selection is not None and bool(name)) or AGY_EXCLUDE_FILES["plugins"] in previous
    kinds = ["skills", "plugins"] if manage_plugins else ["skills"]
    engine = _agy_exclude_plan(project_dir, group, inventory, kinds=kinds)
    affected_worktrees = {}
    for item in engine['files']:
        if item.get('git_exclude'):
            repo = item['git']['repository']
            rows = git_worktrees(repo)
            affected_worktrees[item['path']] = [row['path'] for row in rows or []]
    if warnings and selection is not None and name:
        for item in engine["files"]:
            if item["path"] == AGY_EXCLUDE_FILES["plugins"]:
                item["blocked"] = "; ".join(warnings)
    result = {"project": project_dir, "group_name": name, "definition": entry,
              "agy_plugins": {"selection": selection, "candidates": plugins, "warnings": warnings,
                              "unsupported_skills": [{"name": skill["name"], "path": skill["path"],
                                                       "reason": "skills.json name exclusion does not hide plugin skills"}
                                                      for plugin in plugins for skill in plugin["skills"]]},
              "previous_assignment": read_json(SETS_FILE, {}).get(project_dir),
              "selected_sources": selected, "selected_fingerprints": selected_fingerprints,
              "sources": discovered, "conflicts": conflicts, "affected_worktrees": affected_worktrees,
              "plan": engine}
    try:
        result["codex"] = _codex_group_preview(project_dir, name, approved_enable)
    except (OSError, ValueError, TypeError) as exc:
        if approved_enable:
            raise
        result["codex"] = {"project": project_dir, "group_name": name,
                           "plan": {"files": [{"path": ".codex/config.toml", "blocked": str(exc),
                                               "approval_required": False}]}}
    raw = json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    result["fingerprint"] = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return result


def _group_preview_summary(preview):
    """Summarize the read-only plan; this is not a prediction of cell states."""
    project, entry = preview['project'], preview['definition']
    flat = _expand_group(project, entry)
    selected = set(flat['skills'])
    sources = skill_sources(project)
    skill_count = sum(1 for name in entry.get('skills', [])
                      if name in selected and (flat['sources'].get(name) or sources.get(name)))
    managed = '.claude/skills' in link_dirs(project)
    changed = bool(_override_drift(project, entry)) if managed else False
    if managed and not changed and not flat['split'] and preview['group_name']:
        loose = set(loose_claude_skills(project))
        if selected <= loose:
            local = _local_switches(project)
            plugins = dict(local['enabledPlugins'])
            plugins.update({name: name in set(flat['plugins']) for name in known_plugin_names()})
            overrides = dict(local['skillOverrides'])
            shared = skill_overrides(project)[1]
            for name in loose:
                value = 'user-invocable-only' if name in flat['manual'] else 'on' if name in selected else 'off'
                if value != 'on' or (shared.get(name) in SKILL_OVERRIDE_VALUES and shared[name] != 'on'):
                    overrides[name] = value
                else:
                    overrides.pop(name, None)
            changed = plugins != local['enabledPlugins'] or overrides != local['skillOverrides']
        else:
            changed = None
    elif managed and not changed:
        changed = None
    codex = preview.get('codex', {})
    codex_file = next(iter(codex.get('plan', {}).get('files', [])), {})
    files = [item for item in preview['plan']['files'] if not item.get('blocked') and item.get('approval_required')]
    names = sorted({name for item in files for name in set(item.get('current', [])) ^ set(item.get('value', []))})
    tracked = [item['path'] for item in files if item.get('tracked_approval_required')]
    if codex_file.get('tracked_approval_required'):
        tracked.append(codex_file['path'])
    return {'stopping': not bool(preview['group_name']),
            'already_applied': bool(preview['group_name'] and preview.get('previous_assignment') == preview['group_name']),
            'claude': {'skills': skill_count, 'excluded': len(set(loose_claude_skills(project)) - selected), 'managed': managed,
                       'settings_change': changed},
            'codex': {'changed': bool(codex_file.get('approval_required')), 'blocked': codex_file.get('blocked'),
                      'keys': len(codex_file.get('current', [])), 'command_required': bool(_codex_command(project, entry)),
                      'protected': codex.get('protected', []), 'trust': codex.get('trust')},
            'agy': {'files': [item['path'] for item in files], 'names': names}, 'tracked_files': tracked}


def _agy_public_preview(preview, *, summary=False):
    """Expose changed keys and names without unrelated settings or restore contents."""
    public = copy.deepcopy(preview)
    if summary:
        public['summary'] = _group_preview_summary(preview)
    plan = public["plan"]
    codex = public.get("codex", {})
    codex_plan = codex.pop("plan", {})
    for item in codex_plan.get("files", []):
        if item.get("blocked") or item.get("approval_required"):
            item["agent"] = "codex"
            plan["files"].append(item)
    plan.pop("previous", None)
    for item in plan["files"]:
        before, after = item.get("before"), item.get("after")
        if not item.get("blocked") and before != after:
            a, b = (before or "").splitlines(), (after or "").splitlines()
            item["diff"] = list(difflib.unified_diff(a, b, fromfile="before", tofile="after",
                                                     n=max(len(a), len(b)), lineterm=""))
            def text_format(text):
                if text is None:
                    return None
                crlf = text.count("\r\n")
                lf = text.count("\n") - crlf
                return {"line_endings": "mixed" if crlf and lf else "CRLF" if crlf else "LF" if lf else "none",
                        "final_newline": text.endswith("\n")}
            item["diff_format"] = {"before": text_format(before), "after": text_format(after)}
            if not item["diff"]:
                item["diff"] = ["--- before", "+++ after"]
        item.pop("before", None)
        item.pop("after", None)
        item.pop("record", None)
    return public


def _agy_pending_group_complete(project_dir, pending, record):
    """Recognize a committed group only from assignment and actual disk state."""
    target = pending["target_group"]
    if read_json(SETS_FILE, {}).get(project_dir) != (target or None):
        return False
    try:
        for item in _group_pending_writes(pending):
            if _regular_file_text(_project_file_path(project_dir, item["path"])) != item["after"]:
                return False
        if not target:
            return not any(record.get(key) for key in ("instructions", "links", "enabledPlugins", "skillOverrides", "excludes"))
        status = _task_group_status(project_dir)
        if status["definition"] != "current" or status["instructions"] in ("pending", "conflict"):
            return False
        if ".claude/skills" in link_dirs(project_dir):
            rows = collect_skills({"project_dir": project_dir})["rows"]
            if _agy_claude_missing(project_dir, target, rows):
                return False
        return True
    except (OSError, ValueError, KeyError):
        return False


def _agy_exclude_recover_locked(project_dir, *, finalize_committed=True):
    """Finish an already committed group, otherwise reverse only this write."""
    restore = _agy_restore_read()
    record = restore.get(project_dir, {})
    pending = record.get("agy_pending")
    if not pending:
        return True, ""
    _require_data_files(SETS_FILE + '.restore', SETS_FILE)
    if pending.get("identity") != _checkout_identity(project_dir):
        return False, "checkout identity changed; recovery required"
    if finalize_committed and "target_group" in pending and _agy_pending_group_complete(project_dir, pending, record):
        warning = _agy_exclude_finalize_locked(project_dir)
        return True, "already complete" + (": " + warning if warning else "")
    agents = _group_pending_agents(pending)
    errors = []
    for namespace in ("codex", "agy"):
        for item in reversed(agents.get(namespace, {}).get("writes", [])):
            try:
                path = _project_file_path(project_dir, item["path"])
                current = _regular_file_text(path)
                if current == item["before"]:
                    continue
                if current != item["after"]:
                    raise ValueError("changed during recovery")
                _replace_text(path, item["before"], new_mode=0o666)
            except (OSError, ValueError) as e:
                errors.append(f"{item['path']}: {e}")
    if errors:
        return False, "; ".join(errors)
    before_restore = copy.deepcopy(restore)
    for namespace, agent in agents.items():
        if agent["previous"]:
            record[namespace] = agent["previous"]
        else:
            record.pop(namespace, None)
    record.pop("agy_pending", None)
    if not record:
        restore.pop(project_dir, None)
    codex = agents.get("codex", {})
    old_rules = record.get("codex_excludes", [])
    new_rules = codex.get("next_excludes", [])
    if "agy" in agents or ((old_rules or new_rules) and (codex.get("writes") or old_rules != new_rules)):
        _write_git_excludes(project_dir, restore, before_restore)
    write_json(SETS_FILE + ".restore", restore, ensure_ascii=False, indent=2)
    return True, ""


def _agy_exclude_recover(project_dir):
    with _group_transaction():
        return _agy_exclude_recover_locked(project_dir)


def _agy_exclude_finalize_locked(project_dir):
    restore = _agy_restore_read()
    record = restore[project_dir]
    pending = record["agy_pending"]
    agents = _group_pending_agents(pending)
    for item in _group_pending_writes(pending):
        if _regular_file_text(_project_file_path(project_dir, item["path"])) != item["after"]:
            raise ValueError(f"{item['path']}: write verification failed")
    before_restore = copy.deepcopy(restore)
    warnings = []
    for namespace, agent in agents.items():
        next_excludes = set(agent.get("next_excludes", []))
        for rel in agent["next"]:
            rules = _group_excludes(project_dir, [rel])
            if rules and rules[0] in next_excludes:
                safe, reason = _agy_git_rule_check(project_dir, rel, restore)
                if not safe:
                    next_excludes.discard(rules[0])
                    warnings.append(reason)
        if agent["next"]:
            record[namespace] = agent["next"]
        else:
            record.pop(namespace, None)
        exclude_key = namespace + "_excludes"
        if next_excludes:
            record[exclude_key] = sorted(next_excludes)
        else:
            record.pop(exclude_key, None)
    record.pop("agy_pending")
    if not record:
        restore.pop(project_dir)
    codex = agents.get("codex", {})
    old_rules = before_restore.get(project_dir, {}).get("codex_excludes", [])
    new_rules = restore.get(project_dir, {}).get("codex_excludes", [])
    if "agy" in agents or ((old_rules or new_rules) and (codex.get("writes") or old_rules != new_rules)):
        _write_git_excludes(project_dir, restore, before_restore)
    write_json(SETS_FILE + ".restore", restore, ensure_ascii=False, indent=2)
    if any(item.get("dir_created") for item in agents.get("agy", {}).get("previous", {}).values()):
        try:
            os.rmdir(_project_file_path(project_dir, ".agents"))
        except (OSError, ValueError):
            pass
    return "; ".join(warnings)


def _agy_exclude_apply(plan, approved=False, approved_paths=(), *, partial_release=False, locked=False, defer_commit=False, authorization_fingerprint=None, target_group=None):
    """Apply an unchanged plan only after overall and tracked-file approval."""
    try:
        with (nullcontext() if locked else _group_transaction()):
            _require_data_files(SETS_FILE + '.restore', SETS_FILE)
            project = plan["project"]
            if not approved:
                return False, "approval required"
            blocked = [item["blocked"] for item in plan["files"] if item.get("blocked")]
            if blocked and not partial_release:
                return False, "; ".join(blocked)
            if any(item.get("tracked_approval_required") and item["path"] not in approved_paths for item in plan["files"]):
                return False, "tracked file approval required"
            namespace = plan.get("engine", "agy")
            if namespace not in ("agy", "codex"):
                return False, "unknown settings engine"
            fresh = (_codex_toml_plan(project, plan["desired"]) if namespace == "codex" else
                     _agy_exclude_plan(project, plan["group"], plan["inventory"], plan["kinds"]))
            if fresh != plan:
                return False, "plan changed; preview again"
            restore = _agy_restore_read()
            record = restore.setdefault(project, {})
            writes = [{k: item[k] for k in ("path", "before", "after")} for item in plan["files"] if not item.get("blocked") and item["before"] != item["after"]]
            owned = copy.deepcopy(plan["previous"])
            for item in plan["files"]:
                if not item.get("blocked"):
                    if item["record"]["owned"]:
                        owned[item["path"]] = item["record"]
                    else:
                        owned.pop(item["path"], None)
            changed_paths = {item["path"] for item in plan["files"]}
            untouched = [rel for rel in owned if rel not in changed_paths]
            next_excludes = {rule for rel in untouched for rule in _group_excludes(project, [rel])
                             if rule in record.get(namespace + "_excludes", [])}
            next_excludes.update(item["git_exclude"] for item in plan["files"] if item.get("git_exclude"))
            agent = {"previous": plan["previous"], "writes": writes, "next": owned,
                     "next_excludes": sorted(next_excludes), "stage": "prepared"}
            record["agy_pending"] = {"id": os.urandom(16).hex(), "identity": plan["identity"],
                                     "agents": {namespace: agent}, "fingerprint": authorization_fingerprint}
            if target_group is not None:
                record["agy_pending"]["target_group"] = target_group
            write_json(SETS_FILE + ".restore", restore, ensure_ascii=False, indent=2)
            try:
                for item in writes:
                    path = _project_file_path(project, item["path"])
                    if _regular_file_text(path) != item["before"] or _agy_git_state(project, item["path"]) != next(f["git"] for f in plan["files"] if f["path"] == item["path"]):
                        raise ValueError(f"{item['path']}: changed before write")
                    _replace_text(path, item["after"], new_mode=0o666)
                for item in writes:
                    if _regular_file_text(_project_file_path(project, item["path"])) != item["after"]:
                        raise ValueError(f"{item['path']}: write verification failed")
                agent["stage"] = "written"
                write_json(SETS_FILE + ".restore", restore, ensure_ascii=False, indent=2)
                warning = _agy_exclude_finalize_locked(project) if not defer_commit else ""
                return (False, "; ".join(blocked)) if blocked else (True, warning)
            except (OSError, ValueError) as e:
                try:
                    ok, error = _agy_exclude_recover_locked(project, finalize_committed=False)
                    return False, str(e) + ("; recovery required: " + error if not ok else "")
                except (OSError, ValueError) as recovery_error:
                    return False, f"{e}; recovery required: {recovery_error}"
    except (OSError, ValueError, KeyError, TypeError) as e:
        return False, str(e)


def _agy_exclude_release(project_dir, approved=False, approved_paths=()):
    """Plan and release owned entries, preserving all user entries."""
    plan = _agy_exclude_plan(project_dir, {"skills": [], "agy_plugins": []}, {"skills": [], "plugins": []})
    return _agy_exclude_apply(plan, approved, approved_paths, partial_release=True)


def _group_apply_agent_plans(plans, approved_paths, fingerprint, target_group, *, recheck_codex=None):
    """Journal both validated plans before writing either settings file.

    Caller holds the group lock and commits the journal only after Claude's
    transaction and all disk checks succeed.
    """
    try:
        _require_data_files(SETS_FILE + '.restore', SETS_FILE)
        if not plans:
            return False, "no settings plans"
        project = plans[0]["project"]
        restore = _agy_restore_read()
        record = restore.setdefault(project, {})
        if record.get("agy_pending"):
            return False, "recovery required before another apply"
        agents, ordered = {}, []
        for plan in plans:
            namespace = plan.get("engine", "agy")
            if namespace not in ("agy", "codex") or namespace in agents or plan["project"] != project:
                return False, "invalid settings plans"
            if plan["identity"] != plans[0]["identity"]:
                return False, "checkout changed; preview again"
            blocked = [item["blocked"] for item in plan["files"] if item.get("blocked")]
            if blocked:
                return False, "; ".join(blocked)
            if any(item.get("tracked_approval_required") and item["path"] not in approved_paths for item in plan["files"]):
                return False, "tracked file approval required"
            fresh = (_codex_toml_plan(project, plan["desired"]) if namespace == "codex" else
                     _agy_exclude_plan(project, plan["group"], plan["inventory"], plan["kinds"]))
            if fresh != plan:
                return False, "plan changed; preview again"
            writes = [{k: item[k] for k in ("path", "before", "after")} for item in plan["files"] if item["before"] != item["after"]]
            owned = copy.deepcopy(plan["previous"])
            for item in plan["files"]:
                if item["record"]["owned"]:
                    owned[item["path"]] = item["record"]
                else:
                    owned.pop(item["path"], None)
            changed = {item["path"] for item in plan["files"]}
            rules = {rule for rel in owned if rel not in changed for rule in _group_excludes(project, [rel])
                     if rule in record.get(namespace + "_excludes", [])}
            rules.update(item["git_exclude"] for item in plan["files"] if item.get("git_exclude"))
            agents[namespace] = {"previous": plan["previous"], "next": owned, "writes": writes,
                                 "next_excludes": sorted(rules), "stage": "prepared"}
            ordered.append((namespace, plan))
        ordered.sort(key=lambda pair: ("agy", "codex").index(pair[0]))
        record["agy_pending"] = {"id": os.urandom(16).hex(), "identity": plans[0]["identity"],
                                 "target_group": target_group, "fingerprint": fingerprint, "agents": agents}
        write_json(SETS_FILE + ".restore", restore, ensure_ascii=False, indent=2)
        try:
            for namespace, plan in ordered:
                if namespace == "codex" and recheck_codex and not recheck_codex():
                    raise ValueError("Codex plan changed; preview again")
                for item in agents[namespace]["writes"]:
                    path = _project_file_path(project, item["path"])
                    expected_git = next(f["git"] for f in plan["files"] if f["path"] == item["path"])
                    if _regular_file_text(path) != item["before"] or _agy_git_state(project, item["path"]) != expected_git:
                        raise ValueError(f"{item['path']}: changed before write")
                    _replace_text(path, item["after"], new_mode=0o666)
                for item in agents[namespace]["writes"]:
                    if _regular_file_text(_project_file_path(project, item["path"])) != item["after"]:
                        raise ValueError(f"{item['path']}: write verification failed")
                agents[namespace]["stage"] = "written"
                write_json(SETS_FILE + ".restore", restore, ensure_ascii=False, indent=2)
            return True, ""
        except (OSError, ValueError) as exc:
            try:
                ok, error = _agy_exclude_recover_locked(project, finalize_committed=False)
                return False, str(exc) + ("; recovery required: " + error if not ok else "")
            except (OSError, ValueError) as recovery_error:
                return False, f"{exc}; recovery required: {recovery_error}"
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return False, str(exc)


def _assign_set(name, project_dir, *, agy_inflight=False, atomic=False, verify=None):
    """세트를 프로젝트에 적용한다. 스킬 링크도 플러그인 on/off도 이 프로젝트에만 걸린다
    (플러그인은 settings.local.json의 enabledPlugins에 쓴다).
    name이 빈 문자열이면 이 프로젝트의 배정을 풀고 플러그인과 스킬 스위치를 적용 전 값으로 되돌린다."""
    if not project_dir or not os.path.isdir(project_dir):
        return False, "project not found"
    _require_data_files(SETS_FILE + '.restore', SETS_FILE)
    sets = read_sets()
    if name and name not in sets:
        return False, "unknown set"
    try:
        if not agy_inflight and _agy_restore_read().get(project_dir, {}).get("agy_pending"):
            return False, "Antigravity recovery required"
    except (OSError, ValueError) as e:
        return False, "Antigravity recovery required: " + str(e)
    restore_file = SETS_FILE + ".restore"
    try:
        _sync_worktree_records(project_dir)
    except (OSError, ValueError) as e:
        print(f'agent-hud: could not sync worktree records: {e}', file=sys.stderr)
    before_restore = read_json(restore_file, {})
    restore = copy.deepcopy(before_restore)
    saved = restore.get(project_dir)
    assigned = read_json(SETS_FILE, {})
    before_assigned = copy.deepcopy(assigned)
    entry = sets.get(name, {})
    flat = _expand_group(project_dir, entry)
    # 나눠 켜는 그룹은 플러그인을 끄므로, 링크를 모두 걸 수 있는지 먼저 확인한다
    strict_group = bool(entry.get("instructions") or entry.get("project_only") or flat["split"])
    if name and saved is None:
        saved = restore[project_dir] = {}
    dirs = link_dirs(project_dir)
    sources = skill_sources(project_dir)
    try:
        if flat["conflicts"]:
            raise ValueError(f"{', '.join(sorted(set(flat['conflicts'])))}: two skills in this group use the name")
        if strict_group:
            _check_group_skill_links(project_dir, flat, saved, sources, dirs)
        previous_instructions = saved.get("instructions", {}) if saved is not None else {}
        new_instructions, changes = _plan_group_instructions(project_dir, entry, previous_instructions)
        if changes:
            _write_group_instructions(changes)
            if new_instructions:
                saved["instructions"] = new_instructions
            elif saved is not None:
                saved.pop("instructions", None)
    except (OSError, ValueError) as e:
        return False, str(e)
    pre = _local_switches(project_dir)

    # 1) 스킬: 이 세트 것만 남긴다. 어느 세트에도 없는 스킬 링크는 사용자가 직접 건 것이므로 둔다.
    wanted = set(flat["skills"])
    # 플러그인에서 펼친 스킬은 .claude/skills에만 건다. 다른 폴더에 걸면 그 플러그인을 못 보던 에이전트에 새로 보인다
    # .claude/skills와 .agents/skills가 링크로 한 폴더면 실제 폴더 이름으로 걸고 적는다. 그래야 해제가 지운다
    folders = lambda sk: list(dict.fromkeys(
        _skill_dir(project_dir, d) for d in ([".claude/skills"] if sk in flat["expanded"] else dirs)))
    managed = {sk for v in sets.values() for sk in v["skills"]}
    errors = []
    pins = flat["sources"]
    links = dict(saved.get("links", {})) if saved is not None else {}
    snapshot_names = managed | wanted | {rel.rsplit("/", 1)[-1] for rel in links}
    before_links = _group_link_snapshot(project_dir, snapshot_names)
    for rel, target in list(links.items()):
        folder, _, sk = rel.rpartition("/")
        if folder not in GROUP_LINK_DIRS or not _valid_skill_name(sk):
            continue
        path = _link_path(project_dir, folder, sk)
        source = pins.get(sk) or sources.get(sk)
        real_target = local_path(os.path.join(os.path.dirname(path), target))
        if local_path(os.path.dirname(path)) != os.path.join(local_path(project_dir) or "", folder):
            errors.append(f"{sk}: skill directory is linked or inaccessible")
            continue
        if not os.path.islink(path) or os.readlink(path) != target:
            links.pop(rel)
            if os.path.lexists(path):
                errors.append(f"{sk}: link changed outside Agent HUD")
        elif sk not in wanted or folder not in folders(sk) or real_target != local_path(source):
            try:
                os.unlink(path)
                links.pop(rel)
            except OSError as e:
                errors.append(f"{sk}: {e}")

    for sk in sorted(managed | wanted):
        known = [v["sources"][sk] for v in sets.values() if sk in v.get("sources", {})]
        if sk in sources:
            known.append(sources[sk])
        if sk not in wanted:
            continue    # 그룹에 없는 스킬의 링크는 위에서 HUD가 건 것만 지웠다. 사용자가 건 링크는 둔다

        src = pins.get(sk) or sources.get(sk)
        if not _valid_skill_name(sk) or not src or not _skill_file_readable(src):
            errors.append(f"{sk}: skill source is missing or unreadable")
            continue
        paths = {d: _link_path(project_dir, d, sk) for d in folders(sk)}
        missing = [d for d, path in paths.items() if not os.path.lexists(path)]
        ok, err = link_skill(sk, True, project_dir, src=src, dirs=folders(sk))
        for d, path in paths.items():
            if d in missing and _skill_path_state(project_dir, d, sk, src) == "linked":
                links[f"{d}/{sk}"] = os.readlink(path)
        if not ok:
            errors.append(f"{sk}: {err}")
        elif any(_skill_path_state(project_dir, d, sk, src) == "occupied" and not _same_skill_file(
                os.path.join(path, "SKILL.md"), os.path.join(src, "SKILL.md")) for d, path in paths.items()):
            errors.append(f"{sk}: a different folder with this name is already in the project")
    broken = [sk for sk in flat["needed"] if _skill_path_state(
        project_dir, ".claude/skills", sk, pins.get(sk) or sources.get(sk)) not in ("linked", "original", "occupied")]
    if broken:      # 스킬 없이 플러그인만 꺼지지 않게, 링크와 지침을 되돌리고 그만둔다
        rollback_errors = _rollback_group_files(
            project_dir, before_links, _group_link_snapshot(project_dir, snapshot_names), pre, changes)
        error = "; ".join(errors or [f"{', '.join(broken)}: skill link could not be created"])
        if rollback_errors:
            error += "; rollback incomplete: " + "; ".join(rollback_errors)
        return False, error[:300]
    had_excludes = bool(saved and (saved.get("excludes") or saved.get("exclude_dirty")))
    if saved is not None:
        saved["links"] = links
        if name and (identity := _checkout_identity(project_dir)):
            saved.update(identity)
        claude_dir = _skill_dir(project_dir, ".claude/skills")
        excludes = _group_excludes(project_dir, [rel for rel in links if rel.rpartition("/")[0] == claude_dir
                                                 and rel.rpartition("/")[2] in flat["expanded"]])
        if excludes:
            saved["excludes"] = excludes
        else:
            saved.pop("excludes", None)

    # 이전 분할 적용이 쓴 플러그인 값과 펼친 스킬의 override 중 그대로인 것은 적용 전 값으로 되돌린 뒤 새 정의를 쓴다.
    # 새 정의가 그 키를 안 쓰면(폴더를 바꿨거나 링크가 없어진 스킬) 옛 값이 남는다.
    if name and saved is not None and "split" in saved:
        ok, err = _restore_switches(project_dir, {
            "enabledPlugins": saved.get("enabledPlugins", {}),
            "skillOverrides": {k: e for k, e in saved.get("skillOverrides", {}).items() if k in saved["split"]}})
        if ok:
            del saved["split"]
        else:
            errors.append(err)
    # 2) 플러그인: 해제는 아래에서 적용 전 값으로 되돌린다. .claude/skills를 관리하지 않으면 Claude 설정도 쓰지 않는다.
    if name and ".claude/skills" in dirs:
        # 설치된 플러그인 전부에 값을 적는다. 하나라도 빠뜨리면 그건 전역 값을 물려받아
        # "왜 이게 켜져 있지"가 된다.
        members = set(flat["plugins"])
        ok, err = _set_plugins({pl: pl in members for pl in known_plugin_names()}, project_dir)
        if not ok:
            errors.append(err)
        # 플러그인 밖 스킬도 같은 규칙: 그룹에 있으면 켜고 없으면 끈다. 1)에서 건 링크까지 본 뒤에 센다.
        loose = loose_claude_skills(project_dir)
        if flat["split"]:
            saved["split"] = sorted(nm for nm in loose if nm in flat["needed"])
        if loose:
            manual = set(flat["manual"])
            ok, err = _set_skill_overrides({
                nm: "user-invocable-only" if nm in manual else nm in wanted for nm in loose
            }, project_dir)
            if not ok:
                errors.append(err)

    if name:
        _record_group_writes(saved, pre, _local_switches(project_dir))
    elif saved is not None:
        ok, err = _restore_switches(project_dir, saved)
        if not ok:       # 다시 해제하면 복원할 수 있게 기록을 둔다
            errors.append(err)
        else:
            for key in ("enabledPlugins", "skillOverrides"):
                saved.pop(key, None)
    touch_excludes = had_excludes or bool(saved and saved.get("excludes"))
    if touch_excludes:
        try:
            _write_git_excludes(project_dir, restore, before_restore)
            saved.pop("exclude_dirty", None)
            saved.pop("exclude_dirty_owned", None)
        except (OSError, ValueError) as e:
            saved["exclude_dirty"] = True
            old = before_restore.get(project_dir, {})
            saved["exclude_dirty_owned"] = sorted(set(old.get("excludes", [])) | set(old.get("exclude_dirty_owned", [])))
            errors.append(f"git exclude: {e}")
    if errors and atomic:
        rollback_errors = _rollback_group_files(
            project_dir, before_links, _group_link_snapshot(project_dir, snapshot_names), pre, changes)
        if touch_excludes:
            try:
                _write_git_excludes(project_dir, before_restore, restore)
            except (OSError, ValueError) as exc:
                rollback_errors.append(str(exc))
        message = "; ".join(errors)
        if rollback_errors:
            message += "; rollback incomplete: " + "; ".join(rollback_errors)
        return False, message[:300]
    if errors:
        saved = restore.setdefault(project_dir, {})
        saved["error"] = ("partly applied: " + "; ".join(errors))[:300]
    elif name:
        saved.pop("error", None)
        saved["applied_definition"] = {"name": name, "hash": _group_definition_hash(entry, flat["aliased"])}
    else:
        # A legacy unapproved OFF must not discard ownership of agy settings.
        remaining = {key: saved[key] for key in ("agy", "agy_pending", "agy_excludes", "codex", "codex_excludes") if key in saved} if saved else {}
        if remaining:
            restore[project_dir] = remaining
        else:
            restore.pop(project_dir, None)
    if name:
        assigned[project_dir] = name
    elif not errors:
        assigned.pop(project_dir, None)
    restore_written = False
    try:
        if name or saved is not None:
            write_json(restore_file, restore, ensure_ascii=False, indent=2)
            restore_written = True
        write_json(SETS_FILE, assigned, ensure_ascii=False, indent=2)
    except (OSError, ValueError) as e:
        after_links = _group_link_snapshot(project_dir, snapshot_names)
        rollback_errors = _rollback_group_files(project_dir, before_links, after_links, pre, changes)
        if touch_excludes:
            try:
                _write_git_excludes(project_dir, before_restore, restore)
            except (OSError, ValueError) as exclude_error:
                rollback_errors.append(str(exclude_error))
        if restore_written and not rollback_errors:
            try:
                write_json(restore_file, before_restore, ensure_ascii=False, indent=2)
            except (OSError, ValueError) as restore_error:
                rollback_errors.append(str(restore_error))
        error = f"could not record Task Group: {e}"
        if rollback_errors:
            error += "; rollback incomplete: " + "; ".join(rollback_errors)
        return False, error[:300]
    if verify and not errors:
        try:
            verify_error = verify()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            verify_error = str(exc)
        if verify_error:
            after_links = _group_link_snapshot(project_dir, snapshot_names)
            rollback_errors = _rollback_group_files(project_dir, before_links, after_links, pre, changes)
            if touch_excludes:
                try:
                    _write_git_excludes(project_dir, before_restore, restore)
                except (OSError, ValueError) as exc:
                    rollback_errors.append(str(exc))
            if not rollback_errors:
                try:
                    write_json(restore_file, before_restore, ensure_ascii=False, indent=2)
                    write_json(SETS_FILE, before_assigned, ensure_ascii=False, indent=2)
                except (OSError, ValueError) as exc:
                    rollback_errors.append(str(exc))
            if rollback_errors:
                verify_error += "; rollback incomplete: " + "; ".join(rollback_errors)
            return False, verify_error
    if not errors and not name and not agy_inflight:
        remaining_agy = sorted(restore.get(project_dir, {}).get("agy", {}))
        remaining_codex = sorted(restore.get(project_dir, {}).get("codex", {}))
        if remaining_agy or remaining_codex:
            notice = ("Antigravity exclusions remain: " + ", ".join(remaining_agy) + ". ") if remaining_agy else ""
            if remaining_codex:
                notice += "Codex settings remain: " + ", ".join(remaining_codex) + ". "
            return True, (notice +
                          "For approval and release, apply this group again in HUD and approve OFF, "
                          "or run agent-hud apply with an empty group and the preview fingerprint "
                          "using --agy-fingerprint and --approve-agy-files for tracked files.")
    return (not errors), ("partly applied: " + "; ".join(errors))[:300] if errors else ""


def _agy_group_preflight(name, project_dir):
    sets = read_sets()
    if name and name not in sets:
        raise ValueError("unknown set")
    entry = sets.get(name, {})
    flat = _expand_group(project_dir, entry)
    saved = _agy_restore_read().get(project_dir, {})
    if flat["conflicts"]:
        raise ValueError("two skills in this group use the same name")
    if entry.get("instructions") or entry.get("project_only") or flat["split"]:
        _check_group_skill_links(project_dir, flat, saved, skill_sources(project_dir), link_dirs(project_dir))
    _plan_group_instructions(project_dir, entry, saved.get("instructions", {}))


def _agy_identity_changed(project_dir, saved):
    owned = saved.get("agy", {})
    if not owned:
        return False
    identity = _checkout_identity(project_dir)
    return any("identity" in rec and rec["identity"] != identity for rec in owned.values())


def _group_identity_changes(project_dir, saved):
    if not saved.get("agy") and not saved.get("codex"):
        return {}
    identity = _checkout_identity(project_dir)
    return {namespace: owned for namespace in ("agy", "codex")
            if (owned := saved.get(namespace, {})) and
            any("identity" in rec and rec["identity"] != identity for rec in owned.values())}


def _agy_identity_recovery_plan(project_dir):
    project_dir = os.path.abspath(project_dir)
    saved = _agy_restore_read().get(project_dir, {})
    changed = _group_identity_changes(project_dir, saved)
    identity = _checkout_identity(project_dir)
    pending = saved.get("agy_pending")
    pending_changed = bool(pending and pending.get("identity") != identity)
    if pending and not pending_changed:
        return None
    if pending_changed:
        for namespace, agent in _group_pending_agents(pending).items():
            owned = copy.deepcopy(changed.get(namespace, {}))
            owned.update(agent.get("previous", {}))
            owned.update(agent.get("next", {}))
            for item in agent.get("writes", []):
                owned.setdefault(item["path"], {})
            changed[namespace] = owned
    if not changed:
        return None
    observed = {}
    for namespace, owned in changed.items():
        for rel in sorted(owned):
            text = _regular_file_text(_project_file_path(project_dir, rel))
            if namespace == "codex":
                import tomllib
                tomllib.loads(text or "")
            else:
                _agy_json_object(text, rel)
            observed[rel] = {"content": text, "git": _agy_git_state(project_dir, rel)}
    basis = {"project": project_dir, "identity": identity, "owned": changed, "observed": observed,
             "pending": pending if pending_changed else None}
    raw = json.dumps(basis, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return {"project": project_dir, "fingerprint": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
            "paths": sorted(observed), "namespaces": sorted(changed), "ownership_release": True,
            "pending_release": pending_changed}


def _agy_claude_missing(project_dir, name, rows):
    missing = _group_disk_outcome(project_dir, name, rows)["Claude Code"]["missing"]
    plugins = set(_expand_group(project_dir, read_sets().get(name, {}))["plugins"])
    unavailable = plugins - set(known_plugin_names())
    return [member for member in missing if member not in unavailable]


def _agy_verify_group(project_dir, name):
    if read_json(SETS_FILE, {}).get(project_dir) != (name or None):
        return "group record verification failed"
    if name:
        status = _task_group_status(project_dir)
        if status["instructions"] in ("pending", "conflict"):
            return "group instruction verification failed"
        if ".claude/skills" in link_dirs(project_dir):
            rows = collect_skills({"project_dir": project_dir})["rows"]
            missing = _agy_claude_missing(project_dir, name, rows)
            if missing:
                return "group member verification failed: " + ", ".join(missing)
    return ""


def _agy_group_assign_locked(name, project_dir, fingerprint, approved_paths, codex_enable=()):
    """Apply an explicitly approved preview within the existing group lock."""
    try:
        _require_data_files(SETS_FILE + '.restore', SETS_FILE)
        project_dir = os.path.abspath(project_dir)
        pending = _agy_restore_read().get(project_dir, {}).get("agy_pending")
        identity_recovery = _agy_identity_recovery_plan(project_dir)
        if identity_recovery:
            if identity_recovery["fingerprint"] != fingerprint:
                return False, "checkout identity changed; review ownership recovery"
            if any(path not in approved_paths for path in identity_recovery["paths"]):
                return False, "file approval required for ownership recovery"
            if _agy_identity_recovery_plan(project_dir) != identity_recovery:
                return False, "recovery plan changed; preview again"
            restore = _agy_restore_read()
            before_restore = copy.deepcopy(restore)
            record = restore[project_dir]
            for namespace in identity_recovery["namespaces"]:
                record.pop(namespace, None)
                record.pop(namespace + "_excludes", None)
            if identity_recovery.get("pending_release"):
                record.pop("agy_pending", None)
            if not record:
                restore.pop(project_dir)
            _write_git_excludes(project_dir, restore, before_restore)
            write_json(SETS_FILE + ".restore", restore, ensure_ascii=False, indent=2)
            return False, "settings ownership relinquished; files remain unchanged; preview again"
        if pending:
            if not fingerprint or pending.get("fingerprint") != fingerprint:
                return False, "Antigravity recovery required; original approval needed"
            if any(_agy_git_state(project_dir, item["path"])["tracked"] and item["path"] not in approved_paths
                   for item in _group_pending_writes(pending)):
                return False, "tracked file approval required for recovery"
            ok, error = _agy_exclude_recover_locked(project_dir)
            if not ok:
                return False, "Antigravity recovery required: " + error
            if error.startswith("already complete"):
                if pending.get("target_group") != name:
                    return False, f"{pending.get('target_group') or 'OFF'} completed; {name or 'OFF'}: preview again"
                return True, error.removeprefix("already complete").removeprefix(": ")
            return False, "Antigravity recovered; preview again"
        _agy_group_preflight(name, project_dir)
        preview = _agy_group_preview(project_dir, name, codex_enable)
        if not isinstance(fingerprint, str) or preview["fingerprint"] != fingerprint:
            return False, "plan changed; preview again"
        candidates = [("agy", preview["plan"]), ("codex", preview["codex"]["plan"])]
        plans, blocked = [], []
        for namespace, plan in candidates:
            reasons = [item["blocked"] for item in plan["files"] if item.get("blocked")]
            if reasons:
                blocked.extend(namespace + " settings not applied: " + reason for reason in reasons)
            else:
                plans.append(plan)
        if any(item.get("tracked_approval_required") and item["path"] not in approved_paths
               for plan in plans for item in plan["files"]):
            return False, "tracked file approval required"
        if _agy_group_preview(project_dir, name, codex_enable)["fingerprint"] != fingerprint:
            return False, "plan changed; preview again"
        if not plans:
            ok, error = _assign_set(name, project_dir, atomic=True)
            return (True, "; ".join(blocked)) if ok else (False, error)
        codex_expected = preview["codex"].get("fingerprint")
        recheck_codex = (lambda: _codex_group_preview(project_dir, name, codex_enable, allow_pending=True)["fingerprint"] == codex_expected) if codex_expected else None
        ok, error = _group_apply_agent_plans(plans, approved_paths, fingerprint, name, recheck_codex=recheck_codex)
        if not ok:
            return False, error
        def verify_all_disks():
            error = _agy_verify_group(project_dir, name)
            if error:
                return error
            pending = _agy_restore_read().get(project_dir, {}).get("agy_pending")
            if not pending:
                return "settings recovery record missing"
            for item in _group_pending_writes(pending):
                if _regular_file_text(_project_file_path(project_dir, item["path"])) != item["after"]:
                    return f"{item['path']}: write verification failed"
            return ""
        try:
            ok, error = _assign_set(name, project_dir, agy_inflight=True, atomic=True,
                                    verify=verify_all_disks)
        except (OSError, ValueError) as exc:
            ok, error = False, str(exc)
        if not ok:
            recovered, recovery_error = _agy_exclude_recover_locked(project_dir, finalize_committed=False)
            return False, error + ("; Antigravity recovery required: " + recovery_error if not recovered else "")
        warning = _agy_exclude_finalize_locked(project_dir)
        return True, "; ".join(blocked + ([warning] if warning else []))
    except (OSError, ValueError, KeyError, TypeError) as e:
        return False, str(e)


def assign_set_approved(name, project_dir, fingerprint, approved_paths, codex_enable=()):
    try:
        with _group_transaction():
            return _agy_group_assign_locked(name, project_dir, fingerprint, approved_paths, codex_enable)
    except (OSError, ValueError) as e:
        return False, str(e)


def _agy_approval_input(approval, project_dir):
    if not isinstance(approval, dict) or approval.get("project") != project_dir:
        raise ValueError("Antigravity approval must name this checkout")
    fingerprint, files = approval.get("fingerprint"), approval.get("files")
    enabled = approval.get("codex_enable", [])
    if not isinstance(fingerprint, str) or not isinstance(files, list) or any(not isinstance(x, str) for x in files) or not isinstance(enabled, list) or any(not isinstance(x, str) for x in enabled):
        raise ValueError("Antigravity approval requires fingerprint and file paths")
    return fingerprint, files, enabled


def assign_set_repo(name, project_dir, only_group=None, agy_approvals=None):
    """같은 저장소의 현재 체크아웃만 순서대로 적용한다. 해제(name 이 빈 값)에 only_group 을 주면 그 그룹이 적용된
    체크아웃만 풀고, 다른 그룹을 쓰는 체크아웃은 건너뛴다(결과의 skipped 에 그 그룹 이름)."""
    results = {}
    try:
        with _group_transaction():
            _require_data_files(SETS_FILE + '.restore', SETS_FILE)
            repo = git_repository(project_dir)
            if not repo or local_path(project_dir) != repo["root"]:
                return {"ok": False, "error": "Select a repository checkout root.", "results": results}
            if name and name not in read_sets():
                return {"ok": False, "error": "unknown set", "results": results}
            rows = git_worktrees(repo)
            if not rows:
                return {"ok": False, "error": "Could not list repository worktrees.", "results": results}
            for row in rows:
                path = row["path"]
                preview = None
                try:
                    actual = git_repository(path) if row["available"] else None
                    if actual != {"root": path, "common_dir": repo["common_dir"]}:
                        results[path] = {"ok": False, "error": "Worktree is unavailable."}
                        continue
                    current = read_json(SETS_FILE, {}).get(path, "")
                    if not name and only_group and current not in ("", only_group):
                        results[path] = {"ok": True, "error": "", "skipped": current}
                        continue
                    if agy_approvals is None:
                        try:
                            preview = _agy_public_preview(_agy_group_preview(path, name))
                        except (OSError, ValueError) as exc:
                            preview = {"error": str(exc)}
                        ok, error = _assign_set(name, path)
                    else:
                        preview = None
                        fingerprint, files, enabled = _agy_approval_input(agy_approvals.get(path), path)
                        ok, error = _agy_group_assign_locked(name, path, fingerprint, files, enabled)
                except (OSError, ValueError) as e:
                    ok, error = False, str(e)
                results[path] = {"ok": ok, "error": error}
                if agy_approvals is None and preview is not None:
                    results[path]["agy_preview"] = preview
            success = all(r["ok"] for r in results.values())
            changed = any(r["ok"] or r["error"].startswith("partly applied:") for r in results.values())
            if (name and changed) or (not name and success):
                assigned = read_json(SETS_FILE, {})
                key = repo["common_dir"]
                if assigned.get(key) != (name or None) and (name or only_group is None or assigned.get(key) == only_group):
                    if name:
                        assigned[key] = name
                    else:
                        del assigned[key]
                    write_json(SETS_FILE, assigned, ensure_ascii=False, indent=2)
    except (OSError, ValueError) as e:
        return {"ok": False, "error": str(e), "results": results}
    return {"ok": success, "error": "", "results": results}


SHARED_SETTINGS = os.path.join(".claude", "settings.json")

# 예전 버전은 스킬 차단을 Skill(플러그인@마켓플레이스:스킬)로 썼다. Claude Code는 스킬 이름에 @를 쓰지 않아
# 이 항목은 목록에서도 빠지지 않고 호출도 막지 못했다(센티널 실측, ADR 10). 그 형식만 골라 지운다.
_STALE_SKILL_DENY = re.compile(r"^Skill\([^()@:]+@[^()@:]+:[^()]+\)$")


def remove_stale_skill_denies(project_dir):
    """이 프로젝트 설정에서 효과 없던 스킬 차단 항목을 지우고, 지운 항목을 돌려준다.
    지울 게 없는 파일은 다시 쓰지 않는다."""
    removed = []
    for rel in (LOCAL_SETTINGS, SHARED_SETTINGS):
        try:
            # 링크·하드 링크·특수 파일은 원본을 바꿔야 하므로 건드리지 않고, 쓸 때는 임시 파일로 바꿔 쓴다.
            path = _project_file_path(project_dir, rel)
            text = _regular_file_text(path)
            settings = json.loads(text) if text is not None else None
        except Exception as e:
            if not isinstance(e, json.JSONDecodeError):
                print(f"agent-hud: {os.path.join(project_dir, rel)} 정리 건너뜀: {e}", file=sys.stderr)
            continue
        if not isinstance(settings, dict):
            continue
        perms = settings.get("permissions")
        deny = perms.get("deny") if isinstance(perms, dict) else None
        if not isinstance(deny, list):
            continue
        stale = [e for e in deny if isinstance(e, str) and _STALE_SKILL_DENY.match(e)]
        if not stale:
            continue
        perms["deny"] = [e for e in deny if e not in stale]
        if not perms["deny"]:
            perms.pop("deny")
        if not perms:
            settings.pop("permissions")
        try:
            _replace_text(path, json.dumps(settings, ensure_ascii=False, indent=2))
        except Exception as e:
            print(f"agent-hud: {path} 정리 실패: {e}", file=sys.stderr)
            continue
        removed += stale
        print(f"agent-hud: {path}에서 효과 없는 스킬 차단 {len(stale)}개 삭제: {', '.join(stale)}", file=sys.stderr)
    return removed


def cleanup_known_projects():
    for project_dir in known_projects():
        remove_stale_skill_denies(project_dir)


_last_cpu = [time.monotonic(), sum(os.times()[:2])]


def proc_usage():
    """이 서버 자신의 메모리와 CPU. 폴링하는 도구라 스스로 얼마나 먹는지 보여야 한다.
    stdlib만 쓴다 -- 이걸 위해 psutil을 넣을 이유는 없다."""
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if sys.platform != "darwin":
        rss *= 1024  # 리눅스는 KB, macOS는 바이트로 준다
    now, cpu = time.monotonic(), sum(os.times()[:2])
    dw, dc = now - _last_cpu[0], cpu - _last_cpu[1]
    _last_cpu[0], _last_cpu[1] = now, cpu
    return {"mb": round(rss / 1048576, 1), "cpu": round(dc / dw * 100, 1) if dw > 0.05 else None}


def _group_disk_outcome(project_dir, group, rows):
    """선택한 정의와 지금 파일·설정에서 찾은 구성원을 대조한다."""
    entry = read_sets().get(group, {})
    sources = skill_sources(project_dir)
    flat = _expand_group(project_dir, entry)
    pins, plugins = flat["sources"], flat["plugins"]
    # local_path 는 ".." 를 먼저 접어 realpath 와 달라질 수 있어, 관찰 값(realpath)과 같은 해석으로 맞춘다(/Volumes 는 그대로 제외).
    resolved = lambda path: os.path.realpath(path) if local_path(path) else None
    expected_skills = {name: resolved(pins.get(name) or sources.get(name)) for name in flat["skills"]}
    exposed = session_instructions(project_dir)
    managed = read_json(SETS_FILE + ".restore", {}).get(project_dir, {}).get("instructions", {})
    task_text = entry.get("instructions")
    expected_block = _instruction_block(task_text) if task_text and not any(
        mark in task_text for mark in (GROUP_INSTRUCTION_START, GROUP_INSTRUCTION_END)) else None
    instruction_paths = set()
    for rel, record in managed.items():
        try:
            path = _project_file_path(project_dir, rel)
            text = _regular_file_text(path)
            if (expected_block and record.get("block") == expected_block and text
                    and text.count(expected_block) == 1 and text.count(GROUP_INSTRUCTION_START) == 1
                    and text.count(GROUP_INSTRUCTION_END) == 1):
                instruction_paths.add(os.path.realpath(path))
        except (OSError, ValueError):
            continue
    results = {}
    for agent in ("Codex", "Claude Code", "Antigravity"):
        if agent == "Antigravity":
            # 플러그인에서 펼친 스킬은 .claude/skills 에만 연결된다. 나머지는 .agents/skills 의 링크를 직접 본다.
            wanted = {n: src for n, src in expected_skills.items() if n not in flat["expanded"]}
            missing, outside = _agy_links(project_dir, wanted, rows)
            results[agent] = {
                "expected": len(wanted), "found": len(wanted) - len(missing) - len(outside), "missing": missing,
                "skills_expected": len(wanted), "skills_found": len(wanted) - len(missing) - len(outside),
                # 링크는 있으나 대상이 작업 폴더 밖이라 agy 를 --add-dir 로 띄워야 보이는 스킬과 그 폴더
                "needs_dir": sorted(outside), "add_dirs": sorted(set(outside.values())),
                "instructions": bool(instruction_paths.intersection(exposed[agent])) if task_text else None,
            }
            continue
        found = set()
        for row in rows:
            for skill in row["skills"]:
                if agent != "Claude Code" or (row.get("enabled") is not False and skill.get("override") != "off"):
                    found.update((skill["folder"], source) for source in skill["observed_sources"][agent])
        # 플러그인에서 펼친 스킬은 Claude Code만 읽는다
        wanted = {n: src for n, src in expected_skills.items() if agent == "Claude Code" or n not in flat["expanded"]}
        missing = [name for name, source in wanted.items() if (name, source) not in found]
        skills_found = len(wanted) - len(missing)
        if agent == "Claude Code":
            enabled = {row["name"] for row in rows if row["enabled"] is True}
            missing.extend(name for name in plugins if name not in enabled)
        expected = len(wanted) + (len(plugins) if agent == "Claude Code" else 0)
        results[agent] = {
            "expected": expected, "found": expected - len(missing), "missing": missing,
            "skills_expected": len(wanted), "skills_found": skills_found,
            "instructions": bool(instruction_paths.intersection(exposed[agent])) if task_text else None,
        }
    return results


AGENT_CELLS = ("visible", "exclude", "bundled", "manual", "plugin")
AGY_VERSIONS = "1.5.32·1.6.0"
AGY_BASIS = f"Antigravity 판정은 버전 {AGY_VERSIONS}의 CLI ACP로 확인한 결과입니다(대화형 화면은 확인하지 않았습니다)."


def _agy_conflict_outcome(project_dir, preview, conflict):
    roots = [os.path.join(project_dir, ".agents", "skills"),
             os.path.join(HOME, ".gemini", "config", "skills"),
             os.path.join(HOME, ".agents", "skills")]
    candidates = [item for item in preview["sources"]["excludable"] if item["name"] == conflict["name"]]
    if any(item["name"] == conflict["name"] for item in preview["sources"]["unsupported"]):
        return "unknown"
    rules = _agy_project_exclusions(project_dir, AGY_EXCLUDE_FILES["plugins"])
    for plugin in preview["agy_plugins"]["candidates"]:
        excluded = any(("/" not in rule and rule == plugin["name"]) or
                       ("/" in rule and _agy_path_rule_matches(plugin["path"], rule)) for rule in rules)
        if not plugin["disabled"] and not excluded and any(skill["name"] == conflict["name"] for skill in plugin["skills"]):
            return "unknown"
    ranked = []
    for item in candidates:
        path = item["discovery_path"]
        rank = next((i for i, root in enumerate(roots) if path.startswith(root + os.sep)), None)
        if rank is None:
            return "unknown"
        ranked.append((rank, item))
    if not ranked or not conflict.get("selected"):
        return "unknown"
    best = min(rank for rank, _ in ranked)
    winners = [item for rank, item in ranked if rank == best]
    if len(winners) != 1:
        return "unknown"
    selected_md = os.path.join(conflict["selected"], "SKILL.md")
    return "chosen" if _same_skill_file(winners[0]["skill_file"], selected_md) else "other"


def _agy_group_cells(project_dir, group, entry):
    """Derive the two supported cells from the disk and HUD ownership."""
    saved = read_json(SETS_FILE + ".restore", {}).get(project_dir, {})
    if saved.get("agy_pending") or _agy_identity_changed(project_dir, saved):
        return {"exclude": "recovery", "plugin": "recovery"}, {"error": "recovery required"}
    try:
        preview = _agy_group_preview(project_dir, group)
    except (OSError, ValueError) as exc:
        return {"exclude": "missing", "plugin": "missing"}, {"error": str(exc)}
    by_path = {item["path"]: item for item in preview["plan"]["files"]}
    old = preview["plan"]["previous"]
    conflict_outcomes = [_agy_conflict_outcome(project_dir, preview, conflict) for conflict in preview["conflicts"]]

    def state(kind, rel):
        if kind == "plugins" and entry.get("agy_plugins") is None:
            return "unmanaged"
        item = by_path.get(rel)
        if not item or item.get("blocked"):
            return "missing"
        selected = set(preview["plan"]["group"].get("skills" if kind == "skills" else "agy_plugins") or [])
        owned = set(old.get(rel, {}).get("owned", []))
        current = set(item["current"])
        if kind == "skills" and "other" in conflict_outcomes:
            return "missing"
        if kind == "skills" and "unknown" in conflict_outcomes:
            return "unknown"
        if selected & (current - owned):
            return "missing"
        if kind == "skills" and any(source and any("/" in rule and _agy_path_rule_matches(source, rule) for rule in current - owned)
                                    for source in preview["selected_sources"].values()):
            return "missing"
        if kind == "plugins":
            discovered = preview["agy_plugins"]["candidates"]
            if selected - {plugin["name"] for plugin in discovered}:
                return "missing"
            if selected & set(preview["plan"]["inventory"].get("disabled_plugins", [])):
                return "missing"
            if any(plugin["name"] in selected and any("/" in rule and _agy_path_rule_matches(plugin["path"], rule)
                   for rule in current - owned) for plugin in discovered):
                return "missing"
        candidates = set(preview["plan"]["inventory"].get(kind, [])) - selected
        if kind == "plugins":
            candidates |= set(preview["plan"]["inventory"].get("disabled_plugins", [])) - selected
        if owned - current:
            return "missing"
        if item["before"] != item["after"]:
            return "stale" if old.get(rel) else "approval"
        if not candidates and not owned:
            return "none"
        return "auto" if owned else "done"

    cells = {"exclude": state("skills", AGY_EXCLUDE_FILES["skills"]),
             "plugin": state("plugins", AGY_EXCLUDE_FILES["plugins"])}
    detail = _agy_public_preview(preview)
    selected = set(preview["plan"]["group"]["skills"])
    unhideable = [{"name": item["name"], "path": item["path"], "reason": "cli_global"}
                  for item in preview["sources"]["unsupported"] if item["name"] not in selected]
    plugin_rules = _agy_project_exclusions(project_dir, AGY_EXCLUDE_FILES["plugins"])
    chosen_plugins = set(entry.get("agy_plugins") or [])
    for plugin in preview["agy_plugins"]["candidates"]:
        if plugin["disabled"] or plugin["name"] in chosen_plugins or any(
                ("/" not in rule and rule == plugin["name"]) or
                ("/" in rule and _agy_path_rule_matches(plugin["path"], rule)) for rule in plugin_rules):
            continue
        unhideable.extend({"name": skill["name"], "path": skill["path"], "reason": "plugin_skill"}
                          for skill in plugin["skills"] if skill["name"] not in selected)
    detail["unhideable"] = unhideable
    if unhideable and cells["exclude"] in ("auto", "done", "none"):
        cells["exclude"] = "partial"
    detail["missing"] = []
    for kind, rel in AGY_EXCLUDE_FILES.items():
        cell = "exclude" if kind == "skills" else "plugin"
        if cells[cell] not in ("missing", "unknown"):
            continue
        item = by_path.get(rel, {})
        names = sorted(set(old.get(rel, {}).get("owned", [])) - set(item.get("current", [])))
        reasons = ([item["blocked"]] if item.get("blocked") else []) + item.get("reasons", [])
        detail["missing"].append({"path": rel, "names": names, "reasons": reasons})
    return cells, detail


def _codex_group_cells(project_dir, group, entry):
    """Report actual project effects without claiming ownership on a read."""
    saved = read_json(SETS_FILE + ".restore", {}).get(project_dir, {})
    assigned = read_json(SETS_FILE, {}).get(project_dir) == group
    if saved.get("agy_pending") or _group_identity_changes(project_dir, saved):
        return {"bundled": "recovery", "plugin": "recovery"}, {"error": "recovery required"}
    try:
        preview = _codex_group_preview(project_dir, group)
    except (OSError, ValueError, TypeError) as exc:
        return {"bundled": "missing", "plugin": "missing"}, {"error": str(exc)}
    item = preview["plan"]["files"][0]
    owned = preview["plan"]["previous"].get(".codex/config.toml", {}).get("owned", {})
    changes = item.get("current", [])

    def changed(section):
        return any(c["key"][0] == section for c in changes)

    def has_owned(section):
        return any(json.loads(key)[0] == section for key in owned)

    def state(section, targets, unavailable=False):
        if item.get("blocked"):
            return "missing"
        if unavailable:
            return "missing"
        if not targets and not has_owned(section):
            return "none"
        if preview["trust"] != "trusted":
            return "trust"
        if changed(section):
            if any(json.dumps(c["key"]) in owned and c["before"] != owned[json.dumps(c["key"])]["wrote"]
                   for c in changes if c["key"][0] == section):
                return "missing"
            return "stale" if assigned and has_owned(section) else "approval"
        return "auto" if assigned and has_owned(section) else "done"

    builtin = preview["builtin"]
    needed = builtin["selected"]
    built_missing = bool(needed and (builtin["project_enabled"] is False or
                         builtin["user_disabled"] and builtin["project_enabled"] is not True))
    bundled = state("skills", builtin["candidates"] or needed, built_missing)
    if builtin["status"] == "unknown" and bundled == "none":
        bundled = "unknown"
    remaining = [item for item in builtin["candidates"] if item["name"] not in needed] if needed else []
    if remaining and bundled in ("auto", "done", "none"):
        bundled = "partial"
    selection = preview["selection"]
    if selection is None:
        if item.get("blocked"):
            plugin = "missing" if has_owned("plugins") else "unmanaged"
        elif changed("plugins"):
            plugin = "stale" if assigned else "approval"
        else:
            plugin = "unmanaged"
    else:
        candidates = preview["inventory"]["candidates"]
        protected_missing = bool(preview["protected"])
        missing = bool(preview["inventory"]["not_found"] or
                       set(selection) & set(preview["inventory"]["unsupported"]) or protected_missing)
        plugin = state("plugins", candidates or selection, missing)
        if protected_missing and not item.get("blocked") and preview["trust"] == "trusted":
            plugin = "approval"
        if preview["inventory"]["unsupported"] and plugin in ("auto", "done", "none"):
            plugin = "partial" if preview["inventory"]["supported"] else "unsupported"
    return {"bundled": bundled, "plugin": plugin}, {"protected": preview["protected"], "trust": preview["trust"], "blocked": item.get("blocked"),
            "ancestor_configs": preview["ancestor_configs"],
            "warnings": preview["warnings"], "not_found": preview["inventory"]["not_found"],
            "unsupported": preview["inventory"]["unsupported"], "remaining_builtin": remaining, "path": ".codex/config.toml"}


def _group_agent_status(project_dir, group, rows):
    """한 체크아웃에서 이 그룹이 에이전트마다 칸별로 어떻게 되는지와 필요한 실행 명령 두 개. 카드·CLI·MCP 가 같은 값을 쓴다.
    칸 상태: auto(Agent HUD 가 적용) · done(이미 충족) · none(대상 없음) · missing(누락, 다시 적용)
    · cmd(실행 명령 필요) · unmanaged(이 폴더에서 관리 안 함) · stale(정의가 바뀌어 다시 적용 필요) · unsupported(Agent HUD 미적용)."""
    entry = read_sets().get(group, {})
    outcome = _group_disk_outcome(project_dir, group, rows)
    flat = _expand_group(project_dir, entry)
    managed = ".claude/skills" in link_dirs(project_dir)       # 아니면 Claude Code 설정(플러그인·스킬 스위치)을 쓰지 않는다
    assigned = read_json(SETS_FILE, {}).get(project_dir) == group
    stale = assigned and _task_group_status(project_dir, entry=entry)["definition"] == "stale"
    codex_cmd, codex_hits = _codex_command(project_dir, entry, detail=True)
    cc, cx, agy = outcome["Claude Code"], outcome["Codex"], outcome["Antigravity"]

    def visible(check):
        return ("none" if not check["expected"] else "missing" if check["missing"]
                else "cmd" if check.get("needs_dir") else "auto")
    drift = {d["name"] for d in _override_drift(project_dir, entry)} if not stale else set()
    manual = set(flat["manual"])
    plugins = known_plugin_names()
    agy_cells, agy_detail = _agy_group_cells(project_dir, group, entry)
    codex_cells, codex_detail = _codex_group_cells(project_dir, group, entry)
    cells = {
        "Claude Code": {
            "visible": "unmanaged" if not managed else visible(cc),
            "exclude": "unmanaged" if not managed else "missing" if drift else "auto",
            "manual": "unmanaged" if not managed else "none" if not manual else
                      "missing" if drift & manual or manual & set(cc["missing"]) else "auto",
            "plugin": "unmanaged" if not managed else "none" if not plugins else
                      "missing" if plugins & set(cc["missing"]) else "auto"},
        "Codex": {"visible": visible(cx), "exclude": "cmd" if codex_cmd else "none" if not codex_hits else "done",
                  "bundled": codex_cells["bundled"], "manual": "unsupported", "plugin": codex_cells["plugin"]},
        "Antigravity": {"visible": visible(agy), "exclude": agy_cells["exclude"], "manual": "unsupported", "plugin": agy_cells["plugin"]},
    }
    if stale:
        cells = {a: {c: v if v in ("unsupported", "recovery", "unmanaged", "trust") else "stale" for c, v in row.items()} for a, row in cells.items()}
    return {"disk_outcome": outcome, "cells": cells, "agy_detail": agy_detail, "codex_detail": codex_detail, "agy_versions": AGY_VERSIONS,
            "codex_command": "" if stale else codex_cmd,
            "agy_command": "" if stale else _agy_command(project_dir, agy["add_dirs"])}


def _agent_status_here(project_dir):
    """CLI·MCP 용: 이 폴더에 적용된 그룹의 _group_agent_status. 적용된 그룹이 없으면 None."""
    group = read_json(SETS_FILE, {}).get(project_dir)
    if not group or group not in read_sets():
        return None
    return _group_agent_status(project_dir, group, collect_skills({"project_dir": project_dir})["rows"])


def _agent_command_lines(status):
    """CLI 가 보여 줄 실행 명령 안내(명령은 복사만 하고 Agent HUD 가 실행하지 않는다)."""
    lines = []
    if status:
        labels = {"auto": "자동 적용", "done": "이미 충족", "none": "대상 없음", "missing": "누락", "partial": "일부 적용", "unknown": "확인 불가",
                  "approval": "적용 승인 필요", "stale": "다시 적용 필요", "recovery": "복구 필요", "trust": "프로젝트 신뢰 확인 필요",
                  "unmanaged": "이 폴더에서 관리 안 함", "unsupported": "HUD에서 미적용"}
        agy = status["cells"]["Antigravity"]
        lines.append("Antigravity: 그룹 밖 스킬 숨김 " + labels.get(agy["exclude"], agy["exclude"]) +
                     " · 플러그인 켜기·끄기 " + labels.get(agy["plugin"], agy["plugin"]))
        codex = status["cells"]["Codex"]
        lines.append("Codex: 내장 스킬 숨김 " + labels.get(codex["bundled"], codex["bundled"]) +
                     " · 플러그인 켜기·끄기 " + labels.get(codex["plugin"], codex["plugin"]))
        for item in status.get("agy_detail", {}).get("unhideable", []):
            reason = "CLI 전역 스킬" if item["reason"] == "cli_global" else "플러그인 속 스킬"
            lines.append(f"Antigravity: 숨길 수 없음 · {item['name']} · {item['path']} · {reason}")
    if status and status["codex_command"]:
        lines += ["Codex: 그룹 밖 전역 스킬은 Agent HUD 가 아직 프로젝트 설정으로 끄지 않습니다. 이 명령으로 띄우면 그 실행에서만 숨겨집니다.",
                  status["codex_command"]]
    if status and status["agy_command"]:
        lines += [f"Antigravity: 그룹 링크가 작업 폴더 밖을 가리켜 이 명령으로 띄워야 읽습니다. {AGY_BASIS}", status["agy_command"]]
    return lines


def _group_setup_actions(project_dir, members, rows, project_skills, owned_links):
    """Return navigation targets only when the matching project source can be shown."""
    dirs = link_dirs(project_dir)
    available, origins = {}, {}
    for row in rows:
        for skill in row["skills"]:
            origins.setdefault(skill["folder"], set()).add(skill["real_source"])
            if skill.get("linkable"):
                available[(skill["folder"], skill.get("share_source"))] = skill
    for name, choices in project_skills.items():
        origins.setdefault(name, set()).update(choice["source"] for choice in choices)
    actions = {}
    for member in members:
        if member["kind"] != "skill" or member.get("mode") == "exclude" or member.get("missing"):
            continue
        name = member["name"]
        source = local_path(member["source"])
        if not source or not _valid_skill_name(name):
            continue
        conflicts = origins.get(name, set()) - {source}
        if source not in origins.get(name, ()):
            conflicts = set()
        for rel in dirs:
            state = _skill_path_state(project_dir, rel, name, source)
            if state not in ("occupied", "conflict", "broken"):
                continue
            path = _link_path(project_dir, rel, name)
            try:
                if os.path.islink(path) and os.readlink(path) == owned_links.get(f"{rel}/{name}"):
                    continue
            except OSError:
                continue
            conflicts.add(local_path(path) or path)
        if conflicts:
            actions[name] = {"kind": "compare", "source": source, "alternatives": sorted(conflicts)}
        else:
            skill = available.get((name, source), {})
            states = skill.get("share_states", {})
            claude = ".claude/skills"
            if skill.get("real_source") == source and all(
                    state in ("missing", "linked", "original") for state in states.values()):
                if states.get(claude) == "missing":
                    actions[name] = {"kind": "share", "source": source}
                elif claude not in dirs and _skill_path_state(project_dir, claude, name, source) == "missing":
                    actions[name] = {"kind": "enable_claude", "source": source}
    return actions


def activity_launcher():
    script = os.path.abspath(__file__)
    installed = shutil.which("agent-hud")
    launcher = ([installed] if installed and os.path.dirname(script).endswith("/libexec")
                else [sys.executable, script])
    if os.environ.get("AGENT_HUD_HOME"):
        launcher = ["env", "AGENT_HUD_HOME=" + os.path.abspath(TOOL_DIR), *launcher]
    return launcher


def activity_module():
    # Tests and integrations also load this script by absolute path via importlib.
    directory = os.path.dirname(os.path.abspath(__file__))
    if directory not in sys.path:
        sys.path.insert(0, directory)
    from hud_activity import cli
    return cli



def onboarding_state(project, projects, groups, activity):
    """Inspect only: reuse the activity panel; do not open or migrate its store."""
    paths = {
        "claude": [os.path.join(HOME, ".claude", "settings.json")],
        "codex": [os.path.join(HOME, ".codex", "hooks.json")],
        "agy": [os.path.join(HOME, ".gemini", "config", "hooks.json")],
    }
    if project in projects:
        paths["claude"] += [os.path.join(project, ".claude", name) for name in ("settings.json", "settings.local.json")]
        paths["agy"].append(os.path.join(project, ".agents", "hooks.json"))
    hints = {"claude": [".claude/settings.json", ".claude/projects"],
             "codex": [".codex/config.toml", ".codex/sessions"],
             "agy": [".gemini/antigravity-cli"]}
    def commands(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "command" and isinstance(value, str):
                    yield value
                elif isinstance(value, (dict, list)):
                    yield from commands(value)
        elif isinstance(node, list):
            for value in node:
                yield from commands(value)
    def is_hud_hook(command, provider):
        try:
            args = shlex.split(command)
        except ValueError:
            return False
        if args and os.path.basename(args[0]) == "env":
            args = args[1:]
            while args and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", args[0], re.S):
                args = args[1:]
        if not args:
            return False
        if re.fullmatch(r"python(?:[0-9.]+)?", os.path.basename(args[0])):
            if len(args) < 2 or os.path.basename(args[1]) != "server.py":
                return False
            args = args[1:]
        elif os.path.basename(args[0]) != "agent-hud":
            return False
        return args[1:4] == ["activity", "ingest", provider]
    agents = []
    for provider in ("claude", "codex", "agy"):
        if not (shutil.which(provider) or any(os.path.exists(os.path.join(HOME, hint)) for hint in hints[provider])):
            continue
        found, unreadable, disabled = False, not paths[provider], False
        for path in paths[provider]:
            try:
                with open(path, encoding="utf-8") as f:
                    config = json.load(f)
                if not isinstance(config, dict):
                    unreadable = True
                    continue
                if provider != "agy" and config.get("disableAllHooks") is True:
                    disabled = True
                    continue
                hooks = config.get("agent-hud-activity", {}) if provider == "agy" else config.get("hooks", {})
                found |= any(is_hud_hook(command, provider) for command in commands(hooks))
            except FileNotFoundError:
                pass
            except (OSError, UnicodeError, ValueError):
                unreadable = True
        hook = "installed" if provider == "agy" and found else "missing" if disabled else "unknown" if unreadable else "installed" if found else "missing"
        enabled = None if activity.get("unavailable") or not activity.get("registered") else provider in activity.get("enabled", [])
        agent = {"id": provider, "name": activity_module().PROVIDERS[provider], "hook": hook, "enabled": enabled}
        if provider in ("claude", "codex"):
            command = bool(shutil.which("agent-hud")) or any(os.path.isfile(p) and os.access(p, os.X_OK) for p in
                (os.path.join(HOME, ".local/bin/agent-hud"), "/opt/homebrew/bin/agent-hud", "/usr/local/bin/agent-hud"))
            reason = "connection" if hook != "installed" else "activity" if enabled is not True else "command" if not command else None
            agent["stage_requests"] = {"enabled": reason is None, "reason": reason}
        agents.append(agent)
    return {"agents": agents, "project_count": len(projects),
            "sessions": bool(activity.get("sessions")),
            "group_count": sum(any(m.get("mode") != "exclude" for m in g.get("members", [])) for g in groups.get("groups", [])),
            "commands": activity.get("commands", {}),
            "hook_commands": {p: shlex.join([*activity_launcher(), "activity", "hooks", p]) for p in ("claude", "codex", "agy")},
            "project": project if project in projects else ""}

_BARE_WORKTREES = {}


for _memo_name in ('known_projects', '_project_skill_sources', 'skill_sources', 'link_dirs',
                   '_codex_config', '_checkout_identity', '_skill_root_index',
                   '_loaded_plugin_skills', '_plugin_skill_paths', '_skill_meta'):
    globals()[_memo_name] = _memoized(globals()[_memo_name])


def build_state(project_dir=None):
    previous = getattr(_request_memo, 'cache', None)
    _request_memo.cache = {}
    try:
        state = _build_state(project_dir)
        with _damaged_lock:
            paths = list(_damaged_files)
        for path in paths:
            _data_file_valid(path)
        def shorten(path):
            return '~' + path[len(HOME):] if path.startswith(HOME + os.sep) else path
        with _damaged_lock:
            state['damaged_files'] = [shorten(p) for p in sorted(_damaged_files)]
            state['damaged_backups'] = {shorten(p): shorten(b) for p, b in _damaged_files.items() if b}
        return state
    finally:
        _request_memo.cache = previous


def _recent_group_skills(board):
    # The board comes from the 24-hour activity store; plugin:skill names do not
    # identify a marketplace, so do not guess which installed plugin they mean.
    counts = {}
    for session in board.get("sessions", []):
        if session.get("provider") != "claude":
            continue
        for observation in session.get("observations", []):
            name = observation.get("subject", "")
            if observation.get("kind") in ("skill_invoked", "skill_read") and name and ":" not in name:
                counts[name] = counts.get(name, 0) + 1
    return sorted(counts, key=lambda name: (-counts[name], name))


def _build_state(project_dir=None):
    ctx = {"project_dir": project_dir}
    panels = [panel(ctx) for panel in PANELS]
    groups = next((p for p in panels if "assigned" in p), {})
    skills = next((p for p in panels if "tokens" in p), {})
    if groups and skills:
        project = groups["project_dir"]
        saved = read_json(SETS_FILE + ".restore", {}).get(project, {})
        for group in groups["groups"]:
            owned = saved.get("links", {}) if group["assigned"] else {}
            group["setup_actions"] = _group_setup_actions(
                project, group["members"], skills["rows"], skills["project_skill_options"], owned)
            if group["assigned"]:
                group.update(_group_agent_status(project, group["name"], skills["rows"]))
    projects = known_projects()
    repositories = project_repos(projects)
    for panel in panels:
        if "known_projects" in panel:
            panel["project_repos"] = repositories
    project = project_dir or (projects[0] if projects else PROJECT_DIR)
    session_result = []
    def sessions_reader(home, project):
        if not session_result:
            try:
                session_result.append((True, activity_module()._sessions(home, project)))
            except activity_module().FAILURES as error:
                session_result.append((False, error))
        ok, value = session_result[0]
        if not ok:
            raise value
        return value
    activity = activity_module().read_panel(TOOL_DIR, project, projects, sessions_reader)
    if activity["registered"]:
        activity["commands"] = activity_module().connection_commands(activity_launcher(), project)
    panels.append(activity)
    # The worktree tab joins sessions to every worktree of the repository; the Skills panel already listed them.
    board = activity_module().read_board(TOOL_DIR, project, projects, sessions_reader)
    groups["recent_skills"] = _recent_group_skills(board)
    listed = skills.get("worktrees") if skills.get("project_dir") == project else None
    rows = (listed or {}).get("rows")
    if not rows:
        # A bare main checkout (core.bare=true) has no work tree, so the Skills panel lists nothing.
        common = _git_read(project, "rev-parse", "--path-format=absolute", "--git-common-dir")
        common = local_path(common.removesuffix("\n")) if common else None
        # ponytail: per-process cache; listing ~50 worktrees costs about a second of git calls.
        with _cache_lock:
            hit = _BARE_WORKTREES.get(project)
        if hit and _cache_fresh(hit[0], WORKTREE_POLL_SECONDS, time.time()):
            rows = hit[1]
        else:
            rows = git_worktrees({"root": project, "common_dir": common}) if common else None
            with _cache_lock:
                _BARE_WORKTREES[project] = (time.time(), rows)
    board["worktrees"] = [{"path": row["path"], "branch": row["branch"]}
                          for row in rows or [] if row.get("available")]
    panels.append(board)
    return {"ts": time.time(), "proc": proc_usage(), "panels": panels,
            "onboarding": dict(onboarding_state(project, projects, groups, activity),
                               enabled_skills=sum(1 for row in skills.get("rows", []) if row.get("enabled") is not False
                                                  for sk in row.get("skills", []) if "Claude Code" in sk.get("agents", [])
                                                  and sk.get("enabled") is not False))}


# 화면(HTML·CSS·JS)은 hud_activity/page/ 에 기능별 파일로 나눠 둔다. 시작할 때 page.html 의
# 「<!-- include: 파일 -->」 줄을 그 파일 내용으로 바꿔 지금처럼 한 문서로 보낸다(경로를 늘리지 않는다).
# 파일이 없으면 설치가 깨진 것이므로 FileNotFoundError(빠진 경로)로 시작을 멈춘다.
PAGE_DIR = os.path.join(os.path.dirname(os.path.realpath(__file__)), "hud_activity", "page")


def _page_file(name):
    with open(os.path.join(PAGE_DIR, name), encoding="utf-8") as f:
        return f.read()


PAGE = re.sub(r"^<!-- include: (\S+) -->\n", lambda m: _page_file(m.group(1)), _page_file("page.html"), flags=re.M)


def _png_chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))


def _raster_png(size, pixel):
    """pixel(x, y) -> (r,g,b) 함수를 픽셀마다 불러 PNG로 인코딩한다."""
    rows = bytearray()
    for y in range(size):
        rows.append(0)  # 필터 없음
        for x in range(size):
            rows.extend(pixel(x, y))
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)  # 8bit, RGB
    idat = zlib.compress(bytes(rows), 9)
    return sig + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", idat) + _png_chunk(b"IEND", b"")


def _loadline_icon(size, bg, ring, fill):
    """흘수선 마크: 원 하나를 수평선이 관통하고, 선 아래가 fill로 채워진다.
    이미지 라이브러리 없이 원의 방정식만으로 그린다(스킬 로드 도구가 그림 라이브러리를
    끌어들일 이유가 없다)."""
    cx = cy = size / 2
    radius = size * 0.24
    ring_w = max(1, size * 0.052)
    line_half = size * 0.345

    def pixel(x, y):
        dx, dy = x + 0.5 - cx, y + 0.5 - cy
        r = (dx * dx + dy * dy) ** 0.5
        on_ring = abs(r - radius) <= ring_w / 2
        on_line = abs(dy) <= ring_w / 2 and abs(dx) <= line_half
        if on_ring or on_line:
            return ring
        if r < radius and dy > ring_w / 2:
            return fill
        return bg

    return _raster_png(size, pixel)


ICON_PNG = _loadline_icon(512, bg=(20, 21, 15), ring=(236, 238, 228), fill=(232, 187, 78))
MANIFEST_JSON = json.dumps({
    "name": "Agent HUD", "short_name": "Agent HUD", "start_url": "/",
    "display": "standalone", "background_color": "#14150f", "theme_color": "#1c1e17",
    "icons": [{"src": "/icon.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"}],
}).encode()


def _agy_recovery_public(project):
    try:
        pending = _agy_restore_read().get(os.path.abspath(project), {}).get("agy_pending")
        if pending and pending.get("identity") != _checkout_identity(os.path.abspath(project)):
            return _agy_identity_recovery_plan(project)
        if pending and pending.get("fingerprint"):
            return {"project": os.path.abspath(project), "fingerprint": pending["fingerprint"],
                    "paths": [item["path"] for item in _group_pending_writes(pending)]}
        return _agy_identity_recovery_plan(project)
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return None


def _safe_handler(fn):
    @wraps(fn)
    def wrapped(self):
        self._response_started = False
        self._is_post = fn.__name__ == 'do_POST'
        previous = getattr(_request_memo, 'damaged_rejected', False)
        _request_memo.damaged_rejected = False
        try:
            return fn(self)
        except (BrokenPipeError, ConnectionResetError):
            return
        except DamagedDataError:
            if not self._response_started:
                self._send_json({'ok': False, 'error': 'data file damaged'})
        except Exception:
            traceback.print_exc()
            if not self._response_started:
                try:
                    self._send_json({'ok': False, 'error': 'internal error'}, 500)
                except (BrokenPipeError, ConnectionResetError):
                    pass
        finally:
            _request_memo.damaged_rejected = previous
    return wrapped


class Handler(http.server.BaseHTTPRequestHandler):
    _PROJECT_POST = {
        "/api/toggle", "/api/skilltoggle", "/api/activate", "/api/agy-preview",
        "/api/claudeconnect", "/api/linkdirs", "/api/linkskill",
    }
    _JSON_POST = _PROJECT_POST | {"/api/worktrees", "/api/group", "/api/register", "/api/unregister"}

    def log_message(self, *a): pass

    def end_headers(self):
        self._response_started = True
        return super().end_headers()

    def _local_request(self):
        """Host 가 이 서버의 loopback 주소와 실제 포트일 때만(DNS rebinding 방지), 변경 요청은 거기에 Origin 이 있으면
        같은 출처일 때만 받는다. Origin 이 없는 요청(CLI·세션 훅·MCP)은 브라우저가 보낸 것이 아니므로 받는다."""
        host = self.headers.get("Host")
        if host is not None:
            name, _, port = host.rpartition(":")
            if name not in ("127.0.0.1", "localhost", "[::1]") or port != str(self.server.server_address[1]):
                return False
        origin = self.headers.get("Origin")
        return self.command in ("GET", "HEAD") or origin is None or origin == f"http://{host}"

    def parse_request(self):
        if not super().parse_request():
            return False
        if not self._local_request():
            self.close_connection = True
            self._api_error("forbidden request origin", 403)
            return False
        return True

    def _send_body(self, body, content_type, code=200):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, obj, code=200):
        if code == 200 and isinstance(obj, dict) and obj.get('ok', True) and getattr(self, '_is_post', False) and getattr(_request_memo, 'damaged_rejected', False):
            obj, code = {'ok': False, 'error': 'data file damaged'}, 200
        self._send_body(json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8", code)

    def _api_error(self, message, code=400):
        self._send_json({"ok": False, "error": message}, code)

    @_safe_handler
    def do_GET(self):
        from urllib.parse import urlparse, parse_qs, unquote
        if self.path.startswith("/api/state"):
            qs = parse_qs(urlparse(self.path).query)
            proj = (qs.get("project") or [""])[0] or None
            self._send_json(build_state(proj))
        elif self.path.startswith("/api/content"):
            qs = parse_qs(urlparse(self.path).query)
            path = unquote((qs.get("path") or [""])[0])
            build_state()  # ensure READABLE_PATHS is fresh before checking
            text, err = read_content(path)
            if text is None:
                self._api_error(err, 403)
            else:
                self._send_json({"ok": True, "text": text})
        elif self.path == "/manifest.json":
            self._send_body(MANIFEST_JSON, "application/manifest+json")
        elif self.path == "/icon.png":
            self._send_body(ICON_PNG, "image/png")
        else:
            self._send_body(PAGE.encode(), "text/html; charset=utf-8")

    @_safe_handler
    def do_POST(self):
        route = self.path
        if route == "/api/pick-folder":
            path = pick_folder()
            return self._send_json({"ok": path is not None, "path": path or ""})
        if route == "/api/update":
            prefix = brew_prefix()
            if not prefix:
                return self._api_error("not a Homebrew install")
            ok, err = brew_update(prefix, read_json(UPDATE_CACHE_FILE).get("latest"))
            self._send_json({"ok": ok, "error": err})
            if ok:
                threading.Thread(target=restart_into, args=(prefix,), daemon=True).start()
            return
        if route not in self._JSON_POST:
            return self._api_error("not found", 404)
        try:
            length = int(self.headers.get("Content-Length", 0))
            if length < 0:
                raise ValueError("negative Content-Length")
            payload = json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, TypeError, RecursionError):
            return self._api_error("bad request")
        if not isinstance(payload, dict):
            return self._api_error("bad request")
        project, action = payload.get("project"), payload.get("action")
        if route in self._PROJECT_POST:
            project = project or PROJECT_DIR
        if route in self._PROJECT_POST or (route == "/api/group" and action == "snapshot"):
            if project not in known_projects():
                return self._api_error("unknown project")

        if route == "/api/worktrees":
            repo = git_repository(project)
            # A discovered checkout is usable if its repository is already known.
            known = [git_repository(p) for p in known_projects()]
            if not repo or not any(r and r["common_dir"] == repo["common_dir"] for r in known):
                return self._api_error("unknown repository")
            config = payload.get("config")
            if action == "preview":
                result = preview_worktree_skills(project, payload.get("targets"), config)
            elif action == "apply":
                result = apply_worktree_skills(project, payload.get("targets"), config)
            elif action == "policy" and isinstance(payload.get("enabled"), bool):
                result = set_worktree_policy(project, config, payload["enabled"])
            elif action == "group_auto" and isinstance(payload.get("enabled"), bool):
                result = set_worktree_group_auto(project, payload["enabled"])
            elif action == "override":
                result = set_worktree_override(project, payload.get("target"), payload.get("mode"), config)
            else:
                return self._api_error("unknown action")
            return self._send_json(result)
        if route == "/api/toggle":
            ok, err = set_plugins({payload.get("name", ""): bool(payload.get("enable"))}, project)
        elif route == "/api/skilltoggle":
            value = payload.get("value") if "value" in payload else bool(payload.get("enable"))
            ok, err = set_skill_overrides({payload.get("name", ""): value}, project)
        elif route == "/api/group":
            if action == "snapshot":
                options = {key: payload[key] for key in ("project_only", "instructions", "selected_skills", "require_members") if key in payload}
                if ("require_members" in options and not isinstance(options["require_members"], bool)) or ("project_only" in options and not isinstance(options["project_only"], bool)) or (
                        "selected_skills" in options and options.get("project_only") is not True):
                    return self._api_error("bad request")
                ok, err = snapshot_group(payload.get("group", ""), project, **options)
            elif action == "add_many":
                ok, err = add_group_members(payload.get("group"), payload.get("members"), payload.get("mode"), project)
            else:
                if action in ("agy_plugins", "codex_plugins") and action not in payload:
                    return self._api_error(action + " is required")
                member = payload.get(action) if action in ("agy_plugins", "codex_plugins") else payload.get("member", "") or payload.get("plugin", "")
                ok, err = modify_group(payload.get("action", ""), payload.get("group", ""),
                                       member,
                                       payload.get("kind", "plugin"), payload.get("source"),
                                       payload.get("plugin") if payload.get("member") else None)
        elif route == "/api/agy-preview":
            group = payload.get("group", "")
            if not isinstance(group, str):
                return self._api_error("bad request")
            try:
                scope = payload.get("scope", "project")
                enables = payload.get("codex_enables", {})
                if not isinstance(enables, dict) or any(not isinstance(k, str) or not isinstance(v, list) or
                        any(not isinstance(x, str) for x in v) for k, v in enables.items()):
                    return self._api_error("bad Codex selections")
                if scope == "project":
                    return self._send_json({"ok": True, "preview": _agy_public_preview(_agy_group_preview(project, group, enables.get(project, [])), summary=True)})
                if scope != "repo":
                    return self._api_error("bad request")
                repo = git_repository(project)
                if not repo or local_path(project) != repo["root"]:
                    return self._api_error("Select a repository checkout root.")
                worktrees = git_worktrees(repo)
                if worktrees is None:
                    return self._api_error("Could not list repository worktrees.")
                previews = {}
                from_group = payload.get("from_group")
                if from_group is not None and not isinstance(from_group, str):
                    return self._api_error("bad request")
                assigned = read_json(SETS_FILE, {})
                for row in worktrees:
                    path = row["path"]
                    try:
                        if not row["available"]:
                            raise ValueError("Worktree is unavailable.")
                        current = assigned.get(path, "")
                        if not group and from_group and current not in ("", from_group):
                            previews[path] = {"ok": True, "skipped": current}
                            continue
                        previews[path] = {"ok": True, "preview": _agy_public_preview(_agy_group_preview(path, group, enables.get(path, [])), summary=True)}
                    except (OSError, ValueError) as exc:
                        previews[path] = {"ok": False, "error": str(exc), "recovery": _agy_recovery_public(path)}
                return self._send_json({"ok": all(item["ok"] for item in previews.values()), "previews": previews})
            except (OSError, ValueError) as e:
                return self._send_json({"ok": False, "error": str(e), "recovery": _agy_recovery_public(project)})
        elif route == "/api/activate":
            scope = payload.get("scope", "project")
            group = payload.get("group", "")
            from_group = payload.get("from_group")
            if not isinstance(group, str) or scope not in ("project", "repo") or not (
                    from_group is None or isinstance(from_group, str)):
                return self._api_error("bad request")
            approval = payload.get("agy_approval")
            if scope == "repo":
                approvals = payload.get("agy_approvals")
                if approvals is not None and not isinstance(approvals, dict):
                    return self._api_error("bad Antigravity approvals")
                return self._send_json(assign_set_repo(group, project, from_group, approvals))
            try:
                preview = _agy_public_preview(_agy_group_preview(project, group))
            except (OSError, ValueError) as e:
                preview = {"error": str(e)}
            if approval is None:
                ok, err = assign_set(group, project)
            else:
                try:
                    fingerprint, files, enabled = _agy_approval_input(approval, project)
                    ok, err = assign_set_approved(group, project, fingerprint, files, enabled)
                except ValueError as e:
                    return self._api_error(str(e))
            return self._send_json({"ok": ok, "error": err, "agy_preview": preview})
        elif route == "/api/claudeconnect":
            ok, err = connect_claude(project, bool(payload.get("keep")))
        elif route == "/api/linkdirs":
            ok, err = set_link_dirs(project, payload.get("dirs"))
        elif route == "/api/linkskill":
            names = payload.get("names") or [payload.get("name", "")]
            on = bool(payload.get("on"))
            if "source" in payload:
                if not on or not isinstance(names, list) or len(names) != 1:
                    return self._api_error("bad request")
                ok, err = _share_selected_skill(project, names[0], payload["source"])
            else:
                errors = []
                try:
                    with _group_transaction():
                        for name in names:
                            linked, error = link_skill(name, on, project)
                            if not linked:
                                errors.append(f"{name}: {error}")
                except OSError as e:
                    errors.append(str(e))
                ok, err = not errors, "; ".join(errors[:3])
        elif route == "/api/register":
            path = payload.get("path", "")
            if path and os.path.isdir(path):
                register_project(path)
                return self._send_json({"ok": True})
            return self._api_error("directory not found")
        elif route == "/api/unregister":
            unregister_project(payload.get("path", ""))
            return self._send_json({"ok": True})
        else:
            return self._api_error("not found", 404)
        self._send_json({"ok": ok, "error": err})


# 127.0.0.1로 가는 요청이 환경 변수의 프록시로 새지 않게 한다.
LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def hud_alive(port):
    """그 포트에서 응답하는 게 Agent HUD인지 본다. 다른 프로그램이 그 포트를 쓰는데 열려 있다는
    것만 보고 '이미 떠 있다'고 끝내면, 대시보드가 영영 뜨지 않는다."""
    try:
        with LOCAL.open(f"http://127.0.0.1:{port}/manifest.json", timeout=1) as r:
            return json.loads(r.read()).get("name") == "Agent HUD"
    except Exception:
        return False


def cli_groups(args=()):
    """설정한 그룹 목록을 보거나 현재 스위치를 그룹으로 저장한다."""
    if args:
        if args[0] in ("agy-plugins", "codex-plugins"):
            if len(args) != 3:
                print(USAGE, file=sys.stderr)
                return 2
            try:
                selection = json.loads(args[2])
            except ValueError:
                print("플러그인 선택은 JSON 배열 또는 null이어야 합니다.", file=sys.stderr)
                return 2
            key = "agy_plugins" if args[0] == "agy-plugins" else "codex_plugins"
            ok, error = modify_group(key, args[1], selection)
            if not ok:
                print(error, file=sys.stderr)
                return 1
            print(f'"{args[1]}" {key} 선택 저장')
            return 0
        if args[0] != "save" or len(args) not in (2, 3):
            print(USAGE, file=sys.stderr)
            return 2
        ok, error = snapshot_group(args[1], os.path.abspath(args[2]) if len(args) == 3 else os.getcwd())
        if not ok:
            print(error, file=sys.stderr)
            return 1
        print(f'"{args[1].strip()}" 작업 그룹 저장')
        return 0
    sets = read_sets()
    if not sets:
        print("정의된 작업 그룹이 없습니다. 대시보드에서 만들 수 있습니다.")
        return 0
    here = os.path.abspath(os.getcwd())
    try:
        with _group_transaction():
            _sync_worktree_records(here)
    except (OSError, ValueError) as e:
        print(f'agent-hud: could not sync worktree records: {e}', file=sys.stderr)
    assigned = read_json(SETS_FILE, {}).get(here, "")
    for name, entry in sets.items():
        mark = " ← 이 폴더에 적용됨" if name == assigned else ""
        # 정의에 담은 구성원 수다. 플러그인 속 스킬별 설정과 플러그인이 펼치는 스킬은 세지 않는다
        print(f"{name}  정의: 플러그인 {len(_included(entry, 'plugins'))} · 스킬 {len(_included(entry, 'skills'))}{mark}")
    for line in _agent_command_lines(_agent_status_here(here) if assigned in sets else None):
        print(line)
    return 0


def cli_apply_repo(group, project_dir, approvals=None):
    result = assign_set_repo(group, os.path.abspath(project_dir), agy_approvals=approvals)
    if result["ok"]:
        print(f'워크트리 {len(result["results"])}곳에 반영했습니다. 새 세션에서 확인하세요.')
        for path, state in result["results"].items():
            if state.get("error"):
                print(f'{path}: {state["error"]}', file=sys.stderr)
        if approvals is None:
            for path, item in result["results"].items():
                if "agy_preview" in item:
                    print(f"[{path}] Antigravity·Codex 변경 미리보기 (승인 전):")
                    print(json.dumps(item["agy_preview"], ensure_ascii=False, indent=2))
        for path in result["results"] if group else ():
            lines = _agent_command_lines(_agent_status_here(path))
            if lines:
                print(f"[{path}]")
                print(*lines, sep="\n")
        return 0
    if result["error"]:
        print(result["error"], file=sys.stderr)
    for path, state in result["results"].items():
        if not state["ok"]:
            print(f'{path}: {state["error"]}', file=sys.stderr)
    return 1


def cli_apply(group, project_dir, agy_fingerprint=None, approved_paths=()):
    """그룹을 폴더에 적용한다. 서버가 떠 있지 않아도 된다 -- 같은 함수를 직접 부른다."""
    project_dir = os.path.abspath(project_dir)
    if not os.path.isdir(project_dir):
        print(f"폴더가 없습니다: {project_dir}", file=sys.stderr)
        return 1
    if group and group not in read_sets():
        print(f"해당 작업 그룹이 없습니다: {group}", file=sys.stderr)
        print("agent-hud groups 로 목록을 볼 수 있습니다.", file=sys.stderr)
        return 1
    try:
        preview = _agy_public_preview(_agy_group_preview(project_dir, group))
    except (OSError, ValueError) as e:
        preview = {"error": str(e)}
    register_project(project_dir)      # 대시보드 목록에도 올려둔다
    if agy_fingerprint is None:
        ok, err = assign_set(group, project_dir)
    else:
        ok, err = assign_set_approved(group, project_dir, agy_fingerprint, approved_paths)
    if not ok:
        print(f"적용하지 못했습니다: {err}", file=sys.stderr)
        return 1
    if err:
        print(err, file=sys.stderr)
    what = f'"{group}" 적용' if group else "적용 해제"
    print(f"{what} — {project_dir}")
    print("작업 지침과 플러그인 변경은 새 세션에서 확인하세요.")
    print("Antigravity·Codex 변경 미리보기 (승인 전):")
    print(json.dumps(preview, ensure_ascii=False, indent=2))
    for line in _agent_command_lines(_agent_status_here(project_dir) if group else None):
        print(line)
    return 0


def _registered_task_project(project):
    if not os.path.isabs(project) or not local_path(project) or project not in known_projects():
        raise ValueError("Specify the absolute path of a project registered in Agent HUD.")
    return project


def _task_group_status(project, entry=None):
    assigned = read_json(SETS_FILE, {}).get(project)
    saved = read_json(SETS_FILE + ".restore", {}).get(project, {})
    error = saved.get("error")
    if entry is None:
        entry = read_sets().get(assigned, {})
    instruction_status = "none"
    if saved.get("instructions") or entry.get("instructions"):
        try:
            _, changes = _plan_group_instructions(project, entry, saved.get("instructions", {}))
            instruction_status = "pending" if changes else "applied"
        except (OSError, ValueError):
            instruction_status = "conflict"
    record = saved.get("applied_definition", {})
    definition = "off" if not assigned else "unknown"
    if assigned and record.get("name") == assigned:
        definition = "current" if record.get("hash") == _group_definition_hash(
            entry, _expand_group(project, entry)["aliased"]) else "stale"
    return {"project": project, "task_group": assigned, "instructions": instruction_status, "definition": definition,
            "agy_recovery": "required" if saved.get("agy_pending") or _group_identity_changes(project, saved) else "none",
            "agy_recovery_fingerprint": (saved.get("agy_pending") or {}).get("fingerprint"),
            "agy_recovery_paths": [item.get("path") for item in _group_pending_writes(saved.get("agy_pending"))],
            "last_apply": "partial" if error else "completed" if assigned and saved else "unknown" if assigned else "off",
            "error": error}


def _mcp_list_task_groups():
    return {"task_groups": [{"name": name, "plugins": len(_included(e, "plugins")), "skills": len(_included(e, "skills")),
                             "has_instructions": bool(e.get("instructions"))} for name, e in read_sets().items()]}


def _mcp_get_task_group(name):
    name = name.strip()
    entry = read_sets().get(name)
    if entry is None:
        raise ValueError("unknown Task Group")
    return {"name": name, **entry}


def _mcp_create_task_group(name, instructions=""):
    name = name.strip()
    if not name:
        raise ValueError("set name required")
    entry = {"plugins": [], "skills": []}
    _set_group_instructions(entry, instructions)
    with _group_transaction():
        sets = read_sets()
        if name in sets:
            raise ValueError("Task Group already exists")
        sets[name] = entry
        ok, error = write_sets(sets)
        if not ok:
            raise ValueError(error)
    return {"name": name, **entry}


def _mcp_edit_task_group(name, action, member=None, kind=None, source=None, instructions=None, plugin=None, agy_plugins=None, codex_plugins=None):
    name = name.strip()
    if action in ("agy_plugins", "codex_plugins"):
        other = codex_plugins if action == "agy_plugins" else agy_plugins
        if any(v is not None for v in (member, kind, source, instructions, plugin, other)):
            raise ValueError("Provide only the selected agent's plugins, as null or a list of names.")
        member = agy_plugins if action == "agy_plugins" else codex_plugins
    elif action == "instructions":
        if instructions is None or any(v is not None for v in (member, kind, source, plugin, agy_plugins, codex_plugins)):
            raise ValueError("Provide instructions only. Use an empty string to clear them.")
        member = instructions
    else:
        if agy_plugins is not None or codex_plugins is not None:
            raise ValueError("agent plugin selections are only valid for their own action")
        if action not in ("add", "remove", "manual", "always", "exclude"):
            raise ValueError("unknown Task Group edit action")
        if not member or instructions is not None:
            raise ValueError("Provide the exact member name for this edit.")
        if plugin is not None and action not in ("manual", "always", "exclude"):
            raise ValueError("Give plugin only to change one of its skills with manual, always or exclude.")
        if (action in ("manual", "always") or plugin is not None) and kind is None:
            kind = "skill"
        if kind not in ("skill", "plugin"):
            raise ValueError("Specify kind as skill or plugin.")
        if source is not None and (action != "add" or kind != "skill" or not source):
            raise ValueError("Provide a known source path only when adding a skill.")
    with _group_transaction():
        ok, error = _modify_group(action, name, member, kind, source, existing_only=True, plugin=plugin)
        if not ok:
            raise ValueError(error)
        return _mcp_get_task_group(name)


def _mcp_get_active_task_group(project):
    with _group_transaction():
        project = _registered_task_project(project)
        try:
            _sync_worktree_records(project)     # 옮긴 워크트리의 적용 기록을 화면과 같이 이어받는다
        except (OSError, ValueError) as e:
            print(f'agent-hud: could not sync worktree records: {e}', file=sys.stderr)
        return {**_task_group_status(project), **_mcp_agent_commands(project, True)}


def _mcp_agent_commands(project, wanted):
    """적용된 그룹이 Codex·Antigravity 에서 실행 명령을 필요로 하면 그 명령(복사용, Agent HUD 는 실행하지 않는다)."""
    status = _agent_status_here(project) if wanted else None
    commands = {name: status[key] for name, key in (("Codex", "codex_command"), ("Antigravity", "agy_command"))
                if status and status[key]}
    result = {"agent_cells": status["cells"], "agy_detail": status["agy_detail"], "codex_detail": status["codex_detail"], "agy_versions": AGY_VERSIONS} if status else {}
    if commands:
        result.update(agent_commands=commands, agent_commands_note=AGY_BASIS)
    return result


def _mcp_set_active_task_group(project, task_group):
    with _group_transaction():
        project = _registered_task_project(project)
        if task_group == "":
            raise ValueError("Use null to deactivate a Task Group.")
        try:
            preview = _agy_public_preview(_agy_group_preview(project, task_group or ""))
        except (OSError, ValueError) as e:
            preview = {"error": str(e)}
        ok, error = _assign_set("" if task_group is None else task_group, project)
        result = _task_group_status(project)
        return {**result, "ok": ok, "error": error or result["error"], "agy_preview": preview,
                "next_session": "Start a new agent session in this project to verify the effective instructions and skills.",
                **_mcp_agent_commands(project, ok and task_group)}


def cli_mcp():
    try:
        from mcp.server.fastmcp import FastMCP
    except ImportError:
        print("Agent HUD MCP requires the optional 'mcp>=1.28,<2' SDK in this Python environment.", file=sys.stderr)
        return 1

    mcp = FastMCP("Agent HUD", instructions="Read and edit Agent HUD Task Group definitions, and apply them to registered projects.")

    @mcp.tool()
    def list_task_groups() -> dict:
        """List the Task Groups configured in Agent HUD. plugins and skills count the members saved in the
        definition (not excluded ones); skills a plugin brings along and per-skill settings inside a plugin are not counted."""
        return _mcp_list_task_groups()

    @mcp.tool()
    def get_task_group(name: str) -> dict:
        """Get the saved instructions, plugins, skills and source paths of a named Task Group."""
        return _mcp_get_task_group(name)

    @mcp.tool()
    def create_task_group(name: str, instructions: str = "") -> dict:
        """On user request, create a new Task Group with optional Markdown instructions."""
        return _mcp_create_task_group(name, instructions)

    @mcp.tool()
    def edit_task_group(
        name: str,
        action: Literal["instructions", "add", "remove", "manual", "always", "exclude", "agy_plugins", "codex_plugins"],
        member: str | None = None,
        kind: Literal["skill", "plugin"] | None = None,
        source: str | None = None,
        instructions: str | None = None,
        plugin: str | None = None,
        agy_plugins: list[str] | None = None,
        codex_plugins: list[str] | None = None,
    ) -> dict:
        """On user request, edit an existing Task Group definition.
        For agy_plugins or codex_plugins, null leaves plugins unmanaged; an empty list selects none.

        For instructions, set instructions to Markdown or an empty string to clear it.
        For add, remove or exclude, give the exact member name and kind. Adding a skill can pin
        a known source path. Manual and always change the invocation mode of a member skill.
        Exclude keeps the member in the definition but applies the group without it; always
        (with kind plugin for a plugin) or manual brings it back.
        To change one skill inside a member plugin, give plugin (name@marketplace) and the skill
        folder as member with manual, always or exclude. Such a plugin is switched off when applied
        and its remaining skills are linked into .claude/skills (only when the project manages that folder),
        so they are called /name, or /<plugin>-<skill> when the name matches a Claude Code built-in skill.
        The plugin stays split while any setting remains, even for a skill an update removed; give always to
        delete such a setting.
        """
        return _mcp_edit_task_group(name, action, member, kind, source, instructions, plugin, agy_plugins, codex_plugins)

    @mcp.tool()
    def get_active_task_group(project: str) -> dict:
        """Get the recorded Task Group and status for a registered absolute project path."""
        return _mcp_get_active_task_group(project)

    @mcp.tool()
    def set_active_task_group(project: str, task_group: str | None) -> dict:
        """Change a registered project's Task Group; pass null to deactivate.
        agy_preview includes agy and Codex plans and is read-only; settings require user approval through the HUD or CLI.
        Show the plan to the user and obtain approval before they use either route."""
        return _mcp_set_active_task_group(project, task_group)

    mcp.run(transport="stdio")
    return 0


SETUP_VENV_SECONDS = 120
SETUP_PIP_SECONDS = 600


def _step(label, cmd, timeout):
    print(f"{label}...", flush=True)
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        why = f"no answer after {timeout}s" if isinstance(e, subprocess.TimeoutExpired) else str(e)
        print(f"agent-hud: tokenizer setup failed at: {label} ({why})", file=sys.stderr)
        return False
    if p.returncode != 0:
        tail = (p.stderr or p.stdout).strip().splitlines()[-5:]
        print("agent-hud: tokenizer setup failed at: " + label, file=sys.stderr)
        print("\n".join(tail), file=sys.stderr)
        return False
    return True


def _venv_version():
    """tokenizer venv의 파이썬 (주, 부) 버전. 못 알아내면 None."""
    py = _tokenizer_python()
    if not py:
        return None
    try:
        p = subprocess.run([py, "-I", "-c", "import sys; print(*sys.version_info[:2])"],
                           capture_output=True, text=True, timeout=30)
        major, minor = p.stdout.split()
        return int(major), int(minor)
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None


def cli_tokens(args):
    if args != ["setup"]:
        print(USAGE, file=sys.stderr)
        return 2
    print(f"Tokenizer setup with {sys.executable} (Python {sys.version.split()[0]})")
    print(f"  venv:  {TOKENIZER_VENV}\n  cache: {TOKENIZER_CACHE}")
    os.makedirs(TOKENIZER_CACHE, exist_ok=True)
    is_venv = os.path.isfile(os.path.join(TOKENIZER_VENV, "pyvenv.cfg"))
    if os.path.lexists(TOKENIZER_VENV) and not is_venv and (not os.path.isdir(TOKENIZER_VENV) or os.listdir(TOKENIZER_VENV)):
        # --clear 로 지우는 것은 venv 표시(pyvenv.cfg)가 있는 이 폴더뿐이다. 그 밖의 것은 건드리지 않는다.
        print(f"agent-hud: {TOKENIZER_VENV} exists but is not a tokenizer venv. Move or remove it, then run setup again.",
              file=sys.stderr)
        return 1
    # 다른 파이썬으로 다시 돌렸으면(예: 3.15용 완성품이 없어 python3.13으로) venv도 그 파이썬으로 다시 만든다
    if not (is_venv and _venv_version() == tuple(sys.version_info[:2])):
        if not _step("Recreating the venv for this Python" if is_venv else "Creating the venv",
                     [sys.executable, "-m", "venv"] + (["--clear"] if is_venv else []) + [TOKENIZER_VENV],
                     SETUP_VENV_SECONDS):
            return 1
    # --only-binary: 이 파이썬용 완성품이 없으면 컴파일을 시작하지 말고 바로 알려준다
    if not _step("Installing " + TOKENIZER_REQUIREMENT,
                 [_tokenizer_python() or os.path.join(TOKENIZER_VENV, "bin", "python"), "-m", "pip", "install",
                  "--disable-pip-version-check", "--quiet", "--only-binary=:all:", TOKENIZER_REQUIREMENT],
                 SETUP_PIP_SECONDS):
        print("If no prebuilt tiktoken exists for this Python, run setup with an older python3.x "
              "(for example python3.13).", file=sys.stderr)
        return 1
    print(f"Downloading the {TOKEN_ENCODING} vocabulary (one time, public file)...", flush=True)
    out, err = _run_tokenizer("warm", timeout=300)
    if out is None:
        print(f"agent-hud: tokenizer setup failed ({err}). Check your network and run it again.", file=sys.stderr)
        return 1
    out, err = _run_tokenizer("count", ["hello world"])
    if out is None or out.get("counts") != [2]:
        print(f"agent-hud: tokenizer check failed ({err or 'unexpected result'}).", file=sys.stderr)
        return 1
    print(f'Ready: {TOKEN_ENCODING}, "hello world" = 2 tokens. Counting runs offline from now on.')
    return 0


def cli_worktrees(args):
    """An optional pre-launch command, sharing the dashboard's additive writer."""
    apply = bool(args and args[0] == "apply")
    rest = args[1:] if apply else args
    project = os.path.abspath(rest[0] if rest else os.getcwd())
    repo = git_repository(project)
    if not repo or project != repo["root"]:
        print("저장소의 worktree 루트 폴더를 선택하세요.", file=sys.stderr)
        return 1
    if not apply:
        print(json.dumps(collect_worktrees(project), ensure_ascii=False, indent=2))
        return 0
    policy = read_json(WORKTREE_FILE).get("repos", {}).get(repo["common_dir"], {})
    override = policy.get("overrides", {}).get(project, {})
    if override.get("mode") == "exclude":
        print("이 worktree는 자동 적용에서 제외돼 있습니다.", file=sys.stderr)
        return 1
    config = override.get("config", policy.get("config"))
    if not config:
        print("저장된 스킬 구성이 없습니다. 대시보드에서 먼저 선택하세요.", file=sys.stderr)
        return 1
    with _worktree_transaction():
        data = read_json(WORKTREE_FILE)
        result = _apply_worktree_skills(project, [project], config, data, trusted=True)
        write_json(WORKTREE_FILE, data, ensure_ascii=False, indent=2)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


USAGE = """agent-hud                      대시보드를 띄웁니다
agent-hud open                 대시보드를 브라우저로 엽니다 (꺼져 있으면 띄운 뒤 엽니다)
agent-hud groups               작업 그룹 목록
agent-hud groups save <이름> [폴더]  현재 스위치를 작업 그룹으로 저장
agent-hud groups agy-plugins <이름> <JSON 배열|null>  Antigravity 플러그인 선택 저장
agent-hud groups codex-plugins <이름> <JSON 배열|null>  Codex 플러그인 선택 저장
agent-hud apply <작업 그룹> [폴더]  폴더에 적용 (기본은 현재 폴더)
agent-hud apply --off [폴더]    적용 해제
agent-hud apply <이름|--off> [폴더] --agy-fingerprint <지문> --approve-agy-files [파일...]  승인 적용
agent-hud apply <이름|--off> --repo [폴더]  같은 저장소의 현재 워크트리에 적용 또는 해제
  --agy-approvals-json <JSON>   워크트리 경로별 project·fingerprint·files 승인 객체
agent-hud mcp                  선택 설치한 로컬 MCP 서버 실행
agent-hud worktrees [폴더]      같은 저장소의 worktree와 스킬 파일 상태
agent-hud worktrees apply [폴더] 저장된 스킬 구성 추가 (세션 시작 전 선택 사항)
agent-hud tokens setup         스킬 토큰 수를 세는 도구(tiktoken)를 이 도구 폴더 안에 설치
agent-hud activity              프로젝트별 에이전트 활동 연결 설정 (개요 탭)
agent-hud --version            버전 출력"""


def main():
    if sys.argv[1:2] in (["--version"], ["-V"]):
        print(f"agent-hud {VERSION}")
        sys.exit(0)
    if sys.argv[1:] == ["mcp"]:
        sys.exit(cli_mcp())
    if os.environ.get("CLAUDE_HUD_DISABLE") == "1":
        return
    global PROJECT_DIR
    argv = sys.argv[1:]
    if argv and argv[0] == "activity":
        sys.exit(activity_module().run(argv[1:], TOOL_DIR, read_json(PROJECTS_FILE), activity_launcher()))
    if argv and argv[0] in ("groups", "apply", "worktrees", "tokens", "-h", "--help", "help"):
        if argv[0] in ("-h", "--help", "help"):
            print(USAGE)
            sys.exit(0)
        if argv[0] == "groups":
            sys.exit(cli_groups(argv[1:]))
        if argv[0] == "worktrees":
            sys.exit(cli_worktrees(argv[1:]))
        if argv[0] == "tokens":
            sys.exit(cli_tokens(argv[1:]))
        rest = argv[1:]
        if not rest:
            print(USAGE, file=sys.stderr)
            sys.exit(1)
        group = "" if rest[0] == "--off" else rest[0]
        args, repo, fingerprint, files, approvals = rest[1:], False, None, [], None
        positional = []
        try:
            while args:
                arg, args = args[0], args[1:]
                if arg == "--repo":
                    repo = True
                elif arg == "--agy-fingerprint":
                    fingerprint, args = args[0], args[1:]
                elif arg == "--agy-approvals-json":
                    approvals, args = json.loads(args[0]), args[1:]
                    if not isinstance(approvals, dict):
                        raise ValueError("approvals must be an object")
                elif arg == "--approve-agy-files":
                    while args and not args[0].startswith("--"):
                        files.append(args[0])
                        args = args[1:]
                elif arg.startswith("--"):
                    raise ValueError("unknown option")
                else:
                    positional.append(arg)
            if len(positional) > 1 or (repo and fingerprint is not None) or (not repo and approvals is not None):
                raise ValueError("invalid arguments")
            target = positional[0] if positional else os.getcwd()
            if repo:
                sys.exit(cli_apply_repo(group, target, approvals))
            if files and fingerprint is None:
                raise ValueError("Antigravity fingerprint required")
            sys.exit(cli_apply(group, target, fingerprint, files))
        except (IndexError, ValueError, json.JSONDecodeError):
            print(USAGE, file=sys.stderr)
            sys.exit(2)
    # 모르는 인자로 서버를 띄우면 확인용 명령이 끝나지 않는다
    if argv and argv[0] != "open" and not (argv[0] == "--register" and len(argv) > 1):
        print(USAGE, file=sys.stderr)
        sys.exit(2)
    if len(sys.argv) > 2 and sys.argv[1] == "--register":
        PROJECT_DIR = os.path.abspath(sys.argv[2])
    registering = len(sys.argv) > 2 and sys.argv[1] == "--register"
    opening = bool(argv) and argv[0] == "open"
    port = PORT
    url = f"http://127.0.0.1:{port}"

    def hand_off():
        # 이미 떠 있는 대시보드에 넘긴다. `open`이면 탭만 열고, 아니면(세션 훅, 서비스) 이 폴더만
        # 알려준다. 서비스가 부를 때 탭을 열면 launchd가 되살릴 때마다 탭이 쌓이므로 `open`에서만 연다.
        if opening:
            webbrowser.open(url, new=0, autoraise=True)
            return
        try:
            req = urllib.request.Request(
                f"{url}/api/register",
                data=json.dumps({"path": PROJECT_DIR}).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            LOCAL.open(req, timeout=2)
        except Exception:
            pass

    if hud_alive(port):
        return hand_off()

    if opening:
        # 꺼져 있으면 서버를 따로 띄우고, 응답할 때까지 기다렸다가 연다. 이 명령이 직접 서버가 되면
        # 터미널이나 에이전트의 셸을 붙잡고 끝나지 않고, 그 셸이 닫힐 때 대시보드도 같이 죽는다.
        start_in_background()
        for _ in range(40):
            if hud_alive(port):
                webbrowser.open(url, new=0, autoraise=True)
                return
            time.sleep(0.25)
        print(f"agent-hud: the dashboard did not start. Is another program using port {port}?", file=sys.stderr)
        sys.exit(1)

    try:
        register_project(PROJECT_DIR)
    except DamagedDataError as e:
        print(f'agent-hud: could not register project: {e}', file=sys.stderr)
    cleanup_known_projects()
    socketserver.ThreadingTCPServer.allow_reuse_address = True
    # 다른 프로그램이 이 포트를 쓰고 있으면 옆 번호로 가지 않는다(위 PORT 설명).
    warned = False
    while True:
        try:
            httpd = socketserver.ThreadingTCPServer(("127.0.0.1", port), Handler)
            break
        except OSError:
            if hud_alive(port):
                return hand_off()  # 다른 Agent HUD가 한발 먼저 떴다
            if registering:
                return  # 세션 훅은 기다리지 않는다. 기다리면 세션을 열 때마다 프로세스가 하나씩 쌓인다
            if not warned:
                print(f"agent-hud: port {port} is used by another program. Waiting for it to be free.",
                      file=sys.stderr, flush=True)
                warned = True
            time.sleep(30)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    threading.Thread(target=_update_check_loop, daemon=True).start()
    threading.Thread(target=_worktree_apply_loop, daemon=True).start()
    if not os.environ.pop("AGENT_HUD_NO_BROWSER", None):
        webbrowser.open(url, new=0, autoraise=opening)
    # keep process alive in background; parent hook detaches us
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
