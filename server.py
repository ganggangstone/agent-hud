#!/usr/bin/env python3
"""Agent HUD: live status dashboard for a local Claude Code setup.

Extensibility: add a new panel by writing one function of shape
    def collect_x(ctx) -> dict   and appending it to PANELS.
Add a new plugin group by editing modes.json, or via the "+" button in the
dashboard UI itself — no code change needed either way.
"""
import json, os, re, shlex, urllib.request, http.server, socketserver, threading, webbrowser, sys, time, subprocess, shutil, resource, struct, zlib
from collections import deque
from contextlib import contextmanager
from typing import Literal
import copy, hashlib, stat, tempfile
import fcntl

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

VERSION = "0.8.0"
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


def write_json(path, data, **kw):
    """다 쓴 뒤에 바꿔 끼운다. 쓰는 도중에 읽는 쪽이 반쯤 쓴 파일을 보지 않는다."""
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, **kw)
    os.replace(tmp, path)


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
        except Exception:
            pass


def register_project(path):
    """Record a project dir as 'seen' so the dashboard can offer it in the project dropdown."""
    if path in ("/", HOME):
        return  # server's own cwd under launchd, not a real project
    with _projects_lock:
        projects = read_json(PROJECTS_FILE, {})
        projects[path] = time.time()
        try:
            write_json(PROJECTS_FILE, projects)
        except Exception:
            pass
    if os.path.isdir(path):
        remove_stale_skill_denies(path)


def unregister_project(path):
    """목록에서만 뺀다. 폴더와 그 안의 설정은 건드리지 않는다."""
    with _projects_lock:
        projects = read_json(PROJECTS_FILE, {})
        if projects.pop(path, None) is None:
            return
        try:
            write_json(PROJECTS_FILE, projects)
        except Exception:
            pass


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
    try:
        with open(path) as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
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
        except Exception:
            pass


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
    enabled, has_local = plugin_state(project_dir)
    installed = known_plugin_names()
    sets = read_sets()
    assigned = read_json(SETS_FILE, {}).get(project_dir, "")
    sources = skill_sources(project_dir)
    plugin_sources = _plugin_skill_paths()
    groups = []
    for gname, entry in sets.items():
        plugins = [m for m in entry["plugins"] if m in installed]
        pinned = entry.get("sources", {})
        skills = [sk for sk in entry["skills"] if pinned.get(sk) or sk in sources]
        groups.append({
            "name": gname,
            "assigned": gname == assigned,
            "instructions": entry.get("instructions", ""),
            "status": _task_group_status(project_dir, entry=entry) if gname == assigned else None,
            "members": [{"name": m, "kind": "plugin", "on": bool(enabled.get(m, False))} for m in plugins]
                     + [{"name": sk, "kind": "skill", "source": pinned.get(sk) or sources[sk],
                         "mode": ("manual" if sk in entry.get("manual", ()) else "always")
                                 if local_path(pinned.get(sk) or sources[sk]) not in plugin_sources else None,
                         "on": all(_skill_path_state(project_dir, d, sk, pinned.get(sk) or sources[sk]) in ("linked", "original")
                                   for d in link_dirs(project_dir))} for sk in skills],
            "still_visible": _still_visible(project_dir, entry) if gname == assigned else {},
            "codex_command": _codex_command(project_dir, entry) if gname == assigned else "",
        })
    return {"title": "Groups", "groups": groups,
            "all_plugins": sorted(installed), "all_skills": sorted(sources),
            "skill_choices": {n: [{"source": d, "label": d.replace(HOME, "~", 1)} for d in dirs]
                              for n, dirs in skill_candidates().items() if len(dirs) > 1},
            "assigned": assigned, "project_dir": project_dir, "known_projects": known_projects(),
            "project_groups": {p: g for p, g in read_json(SETS_FILE, {}).items() if g}}


def _outside_group(project_dir, entry):
    """스킬 폴더에서 찾은 것 중 그룹에 없는 항목."""
    sources = skill_sources(project_dir)
    group = {sk: [entry.get("sources", {}).get(sk) or sources.get(sk)] for sk in entry["skills"]}
    for plugin in entry["plugins"]:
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


def _codex_command(project_dir, entry):
    """그룹 밖 스킬을 그 실행에서만 끄는 Codex 명령. 끌 것이 없으면 빈 문자열.
    Codex 0.166 측정: 프로젝트 config.toml의 skills.config는 전역 스킬을 끄지 못하고 실행 시 -c는 끈다."""
    rules = _codex_skill_rules()
    off = {p for hit in _outside_group(project_dir, entry) if "Codex" in hit["agents"]
           for p in hit["codex_paths"] if _codex_skill_enabled(rules, hit["name"], p)}
    if not off:
        return ""
    # -c는 사용자 설정의 목록을 대신한다. 뒤에서 일치한 규칙이 이기므로 기존 순서를 보존한다.
    items = rules + [("path", p, False) for p in sorted(off)]
    value = ",".join(f"{{{key}={json.dumps(v, ensure_ascii=False)},enabled={str(on).lower()}}}"
                     for key, v, on in items)
    return f"cd {shlex.quote(project_dir)} && codex -c {shlex.quote(f'skills.config=[{value}]')}"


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


def _walk_skills(root):
    """root 아래 SKILL.md를 가진 폴더를 {이름: 경로}로. 플러그인은 skills/misc/x처럼 중첩된다."""
    out = {}
    if not os.path.isdir(root):
        return out
    for base, dirs, files in os.walk(root):
        if "SKILL.md" in files:
            out[os.path.basename(base)] = base
            dirs[:] = []  # 스킬 폴더 안으로는 더 들어가지 않는다
    return out


def _list_skills(dir_path):
    """SKILL.md를 가진 폴더를 전부. mattpocock은 skills/misc/<이름>처럼 한 겹 더 들어가
    있어서, 바로 아래만 보면 스킬 37개가 0개로 보인다."""
    out = []
    for sid, path in sorted(_walk_skills(dir_path).items()):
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
    hit = _related_cache.get((path, project_dir))
    if hit and hit[1] == mtime and time.time() - hit[0] < SCAN_TTL:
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
    hit = _scan_cache.get(project_dir)
    if hit and now - hit[0] < SCAN_TTL:
        return hit[1]
    rows, truncated, subprojects = _scan_tree(project_dir)
    rows = [r for r in rows if r["name"] != "CLAUDE.md"]  # 루트 것은 위쪽 고정 행이 보여준다
    for sub in subprojects:
        remember_project(sub)                   # 목록에 올려두면 골라서 볼 수 있다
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
    (".agents/skills", ["Codex", "Cursor", "Copilot"]),
    (".cursor/skills", ["Cursor"]),
    (".codex/skills", ["Cursor"]),
    (".copilot/skills", ["Copilot"]),
    (".gemini/config/skills", ["Antigravity"]),  # agy는 ~/.agents/skills를 읽지 않는다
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


def _scan_codex_bundled(found):
    """Codex가 스킬 폴더 밖에서 읽는 내장 스킬과 플러그인 스킬. 플러그인은 버전 폴더 중 가장 최근 것만 본다."""
    home = os.environ.get("CODEX_HOME") or os.path.join(HOME, ".codex")
    _scan_skill_root(os.path.join(home, "skills", ".system"), "Codex built-in", ["Codex"], found, "")
    cache = os.path.join(home, "plugins", "cache")
    settings = _codex_config().get("plugins")
    settings = settings if isinstance(settings, dict) else {}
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


def _scan_skill_root(root, label, agents, found, prefix=None):
    """링크거나 내용이 똑같은 스킬만 한 행으로 합친다. 내용이 다르면 행을 나누고, 에이전트는 먼저 찾은
    쪽에 둔다. Claude Code만 전역이 프로젝트를 이긴다(공식 문서). Codex는 내용이 다르면 모두 읽는다(0.166 실측).
    prefix를 주면 Codex 내장·플러그인 스킬로 보고, 선언한 이름에 prefix를 붙이며 목록에 안 나오는 것은 뺀다."""
    if not os.path.isdir(root):
        return
    for name in sorted(os.listdir(root)):
        md = os.path.join(root, name, "SKILL.md")
        if not os.path.isfile(md):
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
    """설치된 플러그인 -> {스킬 이름: 폴더 경로}. 플러그인이 곧 스킬 묶음이다."""
    installed = read_json(os.path.join(CLAUDE_DIR, "plugins", "installed_plugins.json")).get("plugins", {})
    out = {}
    for name, entries in installed.items():
        skills = {}
        for e in entries:
            skills.update(_walk_skills(os.path.join(e.get("installPath", ""), "skills")))
        out[name] = skills
    return out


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


def git_worktrees(repo):
    raw = _git_read(repo["root"], "worktree", "list", "--porcelain", "-z")
    if raw is None:
        return None  # distinguish an unavailable Git query from an empty list
    rows, row = [], {}
    for field in raw.split("\0"):
        if not field:
            if row:
                path = local_path(row["path"])
                actual = git_repository(path) if path else None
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


def _worktree_plan(project, targets, config, trusted=False):
    project = local_path(project)
    repo = git_repository(project)
    if not repo or project != repo["root"]:
        raise ValueError("select a repository checkout root")
    config = _validated_worktree_config(project, config, trusted)
    worktrees = git_worktrees(repo)
    if worktrees is None:
        raise ValueError("could not read worktree list")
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


def _apply_worktree_skills(project, targets, config, data, trusted=False):
    try:
        repo, _, rows = _worktree_plan(project, targets, config, trusted)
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


def auto_apply_worktrees_once():
    with _worktree_transaction():
        data = read_json(WORKTREE_FILE)
        before = json.dumps(data, sort_keys=True)
        for common, policy in data.get("repos", {}).items():
            if not policy.get("enabled"):
                continue
            repo = git_repository(policy.get("project"))
            if not repo or repo["common_dir"] != common:
                continue
            rows = git_worktrees(repo)
            if rows is None:
                continue
            seen = set(policy.get("seen", []))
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
                result = _apply_worktree_skills(repo["root"], [path], config, data, trusted=True)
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


def _worktree_apply_loop():
    while True:
        try:
            auto_apply_worktrees_once()
        except Exception as e:
            print(f"agent-hud: worktree skill application failed: {e}", file=sys.stderr)
        time.sleep(WORKTREE_POLL_SECONDS)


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
            "can_apply": local_path(project) == repo["root"], "enabled": bool(policy.get("enabled")),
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
            if state and time.time() - when < TOKEN_FAIL_SECONDS:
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


def _skill_root_index(project_dir):
    """스킬 폴더들을 훑어 {이름: (볼 수 있는 에이전트, 어느 폴더)}."""
    found = {}
    for rel, agents in SKILL_ROOTS_PROJECT:
        _scan_skill_root(os.path.join(project_dir, rel.replace("/", os.sep)), rel, agents, found)
    for rel, agents in SKILL_ROOTS_HOME:
        if rel == ".codex/skills":
            agents = ["Cursor"] + ([] if os.environ.get("CODEX_HOME") else ["Codex"])
        _scan_skill_root(os.path.join(HOME, rel.replace("/", os.sep)), "~/" + rel, agents, found)
    codex_home = os.environ.get("CODEX_HOME")
    if codex_home:
        _scan_skill_root(os.path.join(codex_home, "skills"), "$CODEX_HOME/skills", ["Codex"], found)
    plugins = os.path.join(HOME, ".gemini", "antigravity-cli", "plugins")
    for name in sorted(os.listdir(plugins)) if os.path.isdir(plugins) else []:
        rel = f".gemini/antigravity-cli/plugins/{name}/skills"
        _scan_skill_root(os.path.join(HOME, rel.replace("/", os.sep)), "~/" + rel, ["Antigravity"], found)
    _scan_codex_bundled(found)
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
        skills = _list_skills(os.path.join(install_path, "skills")) if install_path else []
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
            "modes": [m for m, v in sets.items() if name in v["plugins"]],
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
            sk["override"] = overrides.get(name) if overrides.get(name) in SKILL_OVERRIDE_VALUES else "on"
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
        if (json.loads(current) if current is not None else {}) == data:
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
    """이 프로젝트에서 Claude Code가 읽는 플러그인 밖 스킬 -> {스킬 이름: 스킬 행}."""
    out = {}
    for _, hit in _loose_entries(_skill_root_index(project_dir)):
        if "Claude Code" in hit["agents"]:
            out[_skill_meta(hit["path"], os.path.basename(os.path.dirname(hit["path"])))[0]] = hit
    return out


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
        elif shared.get(name) in SKILL_HIDDEN:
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



def read_sets():
    raw = read_json(MODES_FILE, {})
    out = {}
    for name, v in raw.items():
        if isinstance(v, list):
            out[name] = {"plugins": list(v), "skills": []}
        else:
            out[name] = {"plugins": list(v.get("plugins", [])), "skills": list(v.get("skills", []))}
            if isinstance(v.get("sources"), dict) and v["sources"]:     # {스킬: 고른 원본 폴더}
                out[name]["sources"] = dict(v["sources"])
            if isinstance(v.get("manual"), list):
                manual = [skill for skill in out[name]["skills"] if skill in v["manual"]]
                if manual:
                    out[name]["manual"] = manual
            if isinstance(v.get("instructions"), str) and v["instructions"].strip():
                out[name]["instructions"] = v["instructions"]
            if v.get("project_only") is True:
                out[name]["project_only"] = True
    return out


def write_sets(sets):
    try:
        write_json(MODES_FILE, sets, ensure_ascii=False, indent=2)
        return True, ""
    except Exception as e:
        return False, str(e)


def modify_group(action, group, member, kind="plugin", source=None):
    try:
        with _group_transaction():
            return _modify_group(action, group, member, kind, source)
    except OSError as e:
        return False, str(e)


def _set_group_instructions(entry, instructions):
    if not isinstance(instructions, str) or any(mark in instructions for mark in (GROUP_INSTRUCTION_START, GROUP_INSTRUCTION_END)):
        raise ValueError("invalid task instructions")
    if instructions.strip():
        entry["instructions"] = instructions
    else:
        entry.pop("instructions", None)


def _modify_group(action, group, member, kind, source, *, existing_only=False):
    group = group.strip() if isinstance(group, str) else ""
    if not group:
        return False, "set name required"
    sets = read_sets()
    if existing_only and group not in sets:
        return False, "unknown Task Group"
    if action == "instructions":
        entry = sets.get(group, {"plugins": [], "skills": []})
        try:
            _set_group_instructions(entry, member)
        except ValueError as e:
            return False, str(e)
        if group in sets or "instructions" in entry:
            sets[group] = entry
        return write_sets(sets)
    key = "skills" if kind == "skill" else "plugins"
    if action == "add" and kind == "plugin" and member not in known_plugin_names():
        return False, "unknown plugin"
    if action == "add" and kind == "skill" and member not in skill_sources(PROJECT_DIR):
        return False, "unknown skill"
    if source and (kind != "skill" or source not in skill_candidates().get(member, [])):
        return False, "unknown skill source"
    if action in ("manual", "always"):
        entry = sets.get(group, {})
        if kind != "skill" or member not in entry.get("skills", ()):
            return False, "unknown task group skill"
        if action == "manual":
            actual = entry.get("sources", {}).get(member) or skill_sources(PROJECT_DIR).get(member)
            if local_path(actual) in _plugin_skill_paths():
                return False, "plugin skills switch with their plugin"
            manual = entry.setdefault("manual", [])
            if member not in manual:
                manual.append(member)
        else:
            _remove_manual_skill(entry, member)
        return write_sets(sets)
    if action == "add":
        entry = sets.setdefault(group, {"plugins": [], "skills": []})
        if member not in entry[key]:
            entry[key].append(member)
        if source:
            entry.setdefault("sources", {})[member] = source
    elif action == "remove":
        entry = sets.get(group)
        if entry and member in entry[key]:
            entry[key].remove(member)
            if kind == "skill":
                _remove_manual_skill(entry, member)
                sources = entry.get("sources", {})
                sources.pop(member, None)
                if not sources:
                    entry.pop("sources", None)
            if not existing_only and not any(entry.values()) and group not in read_json(SETS_FILE, {}).values():
                del sets[group]
    else:
        return False, "unknown action"
    return write_sets(sets)


def _remove_manual_skill(entry, member):
    manual = entry.get("manual", [])
    if member in manual:
        manual.remove(member)
        if not manual:
            del entry["manual"]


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
            value = overrides.get(_frontmatter(path)[0])
            if value == "off":
                continue
            options.setdefault(folder, {})[source] = {
                "source": source,
                "manual": value == "user-invocable-only" or _manual_only(path),
            }
    return {name: list(variants.values()) for name, variants in sorted(options.items())}


def snapshot_group(name, project_dir, *, project_only=False, instructions="", selected_skills=None):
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
                enabled, _ = plugin_state(project_dir)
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
                entry = {"plugins": sorted(p for p in known_plugin_names() if enabled.get(p)), "skills": list(pins)}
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


def _group_definition_hash(entry):
    members = {key: sorted(set(entry.get(key, ()))) for key in ("plugins", "skills", "manual")}
    pins = entry.get("sources", {})
    members["sources"] = {name: pins[name] for name in members["skills"] if name in pins}
    members["instructions"] = entry.get("instructions", "").rstrip()
    members["project_only"] = bool(entry.get("project_only"))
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


def _replace_text(path, text):
    if text is None:
        os.unlink(path)
        return
    parent = os.path.dirname(path)
    os.makedirs(parent, exist_ok=True)
    mode = stat.S_IMODE(os.stat(path).st_mode) if os.path.exists(path) else 0o600
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=parent, delete=False) as f:
        tmp = f.name
        try:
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


def _adopt_legacy_group_links(project_dir, entry, sources):
    """이전 Agent HUD가 배정한 그룹의 원본과 일치하는 링크만 이어받는다."""
    links = {}
    for path, target in _group_link_snapshot(project_dir, entry.get("skills", [])).items():
        if target is None:
            continue
        name = os.path.basename(path)
        source = entry.get("sources", {}).get(name) or sources.get(name)
        if source and local_path(os.path.join(os.path.dirname(path), target)) == local_path(source):
            links[os.path.relpath(path, project_dir)] = target
    return links


def _check_group_skill_links(project_dir, entry, saved, sources, dirs):
    """충돌이 이미 보이는 경우 지침과 링크를 바꾸기 전에 알린다."""
    links = saved.get("links", {})
    for name in entry["skills"]:
        src = entry.get("sources", {}).get(name) or sources.get(name)
        if not _valid_skill_name(name) or not src or not _skill_file_readable(src):
            raise ValueError(f"{name}: skill source is missing or unreadable")
        for folder in dirs:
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


def _assign_set(name, project_dir):
    """세트를 프로젝트에 적용한다. 스킬 링크도 플러그인 on/off도 이 프로젝트에만 걸린다
    (플러그인은 settings.local.json의 enabledPlugins에 쓴다).
    name이 빈 문자열이면 이 프로젝트의 배정을 풀고 플러그인과 스킬 스위치를 적용 전 값으로 되돌린다."""
    if not project_dir or not os.path.isdir(project_dir):
        return False, "project not found"
    sets = read_sets()
    if name and name not in sets:
        return False, "unknown set"
    restore_file = SETS_FILE + ".restore"
    before_restore = read_json(restore_file, {})
    restore = copy.deepcopy(before_restore)
    saved = restore.get(project_dir)
    assigned = read_json(SETS_FILE, {})
    entry = sets.get(name, {})
    strict_group = bool(entry.get("instructions") or entry.get("project_only"))
    owned_links = strict_group or bool(saved and (saved.get("owned_links") or saved.get("instructions")))
    legacy_links = not owned_links
    if name and saved is None:
        saved = restore[project_dir] = {}
    dirs = link_dirs(project_dir)
    sources = skill_sources(project_dir)
    if owned_links and saved is not None and "links" not in saved:
        old_entry = sets.get(assigned.get(project_dir), {})
        if old_entry and not (old_entry.get("instructions") or old_entry.get("project_only")):
            saved["links"] = _adopt_legacy_group_links(project_dir, old_entry, sources)
    try:
        if strict_group:
            _check_group_skill_links(project_dir, entry, saved, sources, dirs)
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
    wanted = set(sets.get(name, {}).get("skills", [])) if name else set()
    managed = {sk for v in sets.values() for sk in v["skills"]}
    errors = []
    pins = sets.get(name, {}).get("sources", {}) if name else {}
    links = dict(saved.get("links", {})) if saved is not None else {}
    snapshot_names = managed | {rel.rsplit("/", 1)[-1] for rel in links}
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
        elif sk not in wanted or folder not in dirs or real_target != local_path(source):
            try:
                os.unlink(path)
                links.pop(rel)
            except OSError as e:
                errors.append(f"{sk}: {e}")

    for sk in sorted(managed):
        known = [v["sources"][sk] for v in sets.values() if sk in v.get("sources", {})]
        if sk in sources:
            known.append(sources[sk])
        if sk not in wanted:
            if not known or not _valid_skill_name(sk):
                continue
            if legacy_links:
                ok, err = link_skill(sk, False, project_dir, src=known[0], also=known, dirs=dirs)
                if not ok:
                    errors.append(f"{sk}: {err}")
            continue

        src = pins.get(sk) or sources.get(sk)
        if not _valid_skill_name(sk) or not src or not _skill_file_readable(src):
            errors.append(f"{sk}: skill source is missing or unreadable")
            continue
        if legacy_links and any(_skill_path_state(project_dir, d, sk, src) in ("conflict", "broken") for d in dirs):
            link_skill(sk, False, project_dir, src=src, also=known)
        paths = {d: _link_path(project_dir, d, sk) for d in dirs}
        missing = [d for d, path in paths.items() if not os.path.lexists(path)]
        ok, err = link_skill(sk, True, project_dir, src=src, dirs=dirs)
        for d, path in paths.items():
            if d in missing and _skill_path_state(project_dir, d, sk, src) == "linked":
                links[f"{d}/{sk}"] = os.readlink(path)
        if not ok:
            errors.append(f"{sk}: {err}")
        elif any(_skill_path_state(project_dir, d, sk, src) == "occupied" and not _same_skill_file(
                os.path.join(path, "SKILL.md"), os.path.join(src, "SKILL.md")) for d, path in paths.items()):
            errors.append(f"{sk}: a different folder with this name is already in the project")
    if saved is not None:
        saved["links"] = links
        saved["owned_links"] = owned_links

    # 2) 플러그인: 해제는 아래에서 적용 전 값으로 되돌린다. .claude/skills를 관리하지 않으면 Claude 설정도 쓰지 않는다.
    if name and ".claude/skills" in dirs:
        # 설치된 플러그인 전부에 값을 적는다. 하나라도 빠뜨리면 그건 전역 값을 물려받아
        # "왜 이게 켜져 있지"가 된다.
        members = set(sets[name]["plugins"])
        ok, err = _set_plugins({pl: pl in members for pl in known_plugin_names()}, project_dir)
        if not ok:
            errors.append(err)
        # 플러그인 밖 스킬도 같은 규칙: 그룹에 있으면 켜고 없으면 끈다. 1)에서 건 링크까지 본 뒤에 센다.
        loose = loose_claude_skills(project_dir)
        if loose:
            manual = set(entry.get("manual", ()))
            ok, err = _set_skill_overrides({
                nm: "user-invocable-only" if hit["name"] in manual or nm in manual
                else hit["name"] in wanted or nm in wanted
                for nm, hit in loose.items()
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
    if errors:
        saved = restore.setdefault(project_dir, {})
        saved["error"] = ("partly applied: " + "; ".join(errors))[:300]
    elif name:
        saved.pop("error", None)
        saved["applied_definition"] = {"name": name, "hash": _group_definition_hash(entry)}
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
        if restore_written and not rollback_errors:
            try:
                write_json(restore_file, before_restore, ensure_ascii=False, indent=2)
            except (OSError, ValueError) as restore_error:
                rollback_errors.append(str(restore_error))
        error = f"could not record Task Group: {e}"
        if rollback_errors:
            error += "; rollback incomplete: " + "; ".join(rollback_errors)
        return False, error[:300]
    return (not errors), ("partly applied: " + "; ".join(errors))[:300] if errors else ""


def assign_set_repo(name, project_dir):
    """같은 저장소의 현재 체크아웃만 순서대로 적용한다."""
    results = {}
    try:
        with _group_transaction():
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
                try:
                    actual = git_repository(path) if row["available"] else None
                    if actual != {"root": path, "common_dir": repo["common_dir"]}:
                        results[path] = {"ok": False, "error": "Worktree is unavailable."}
                        continue
                    ok, error = _assign_set(name, path)
                except (OSError, ValueError) as e:
                    ok, error = False, str(e)
                results[path] = {"ok": ok, "error": error}
            success = all(r["ok"] for r in results.values())
            changed = any(r["ok"] or r["error"].startswith("partly applied:") for r in results.values())
            if (name and changed) or (not name and success):
                assigned = read_json(SETS_FILE, {})
                key = repo["common_dir"]
                if assigned.get(key) != (name or None):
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
        path = os.path.join(project_dir, rel)
        if not os.path.isfile(path):
            continue
        settings = read_json(path, {})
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
            with open(path, "w") as f:
                json.dump(settings, f, ensure_ascii=False, indent=2)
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
    pins = entry.get("sources", {})
    expected_skills = {name: local_path(pins.get(name) or sources.get(name)) for name in entry.get("skills", [])}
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
    for agent in ("Codex", "Claude Code"):
        found = set()
        for row in rows:
            for skill in row["skills"]:
                if agent != "Claude Code" or (row.get("enabled") is not False and skill.get("override") != "off"):
                    found.update((skill["folder"], source) for source in skill["observed_sources"][agent])
        missing = [name for name, source in expected_skills.items() if (name, source) not in found]
        if agent == "Claude Code":
            enabled = {row["name"] for row in rows if row["enabled"] is True}
            missing.extend(name for name in entry.get("plugins", []) if name not in enabled)
        expected = len(expected_skills) + (len(entry.get("plugins", [])) if agent == "Claude Code" else 0)
        results[agent] = {
            "expected": expected, "found": expected - len(missing), "missing": missing,
            "instructions": bool(instruction_paths.intersection(exposed[agent])) if task_text else None,
        }
    return results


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
        if member["kind"] != "skill":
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


_BARE_WORKTREES = {}


def build_state(project_dir=None):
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
                group["disk_outcome"] = _group_disk_outcome(project, group["name"], skills["rows"])
    projects = known_projects()
    project = project_dir or (projects[0] if projects else PROJECT_DIR)
    activity = activity_module().read_panel(TOOL_DIR, project, projects)
    if activity["registered"]:
        activity["commands"] = activity_module().connection_commands(activity_launcher(), project)
    panels.append(activity)
    # The worktree tab joins sessions to every worktree of the repository; the Skills panel already listed them.
    board = activity_module().read_board(TOOL_DIR, project, projects)
    listed = skills.get("worktrees") if skills.get("project_dir") == project else None
    rows = (listed or {}).get("rows")
    if not rows:
        # A bare main checkout (core.bare=true) has no work tree, so the Skills panel lists nothing.
        common = _git_read(project, "rev-parse", "--path-format=absolute", "--git-common-dir")
        common = local_path(common.removesuffix("\n")) if common else None
        # ponytail: per-process cache; listing ~50 worktrees costs about a second of git calls.
        hit = _BARE_WORKTREES.get(project)
        if hit and time.time() - hit[0] < WORKTREE_POLL_SECONDS:
            rows = hit[1]
        else:
            rows = git_worktrees({"root": project, "common_dir": common}) if common else None
            _BARE_WORKTREES[project] = (time.time(), rows)
    board["worktrees"] = [{"path": row["path"], "branch": row["branch"]}
                          for row in rows or [] if row.get("available")]
    panels.append(board)
    return {"ts": time.time(), "proc": proc_usage(), "panels": panels}


PAGE = r"""<!doctype html><html><head><meta charset="utf-8">
<title>Agent HUD</title>
<link rel="manifest" href="/manifest.json">
<style>
/* 팔레트: GitHub Primer 토큰을 그대로 쓰고 있던 걸 우리 값으로 교체(2026-09).
   변수 이름·개수는 그대로, 값만 바꿨다 -- getdesign.md의 PostHog/OpenCode/Linear
   DESIGN.md를 참고해 올리브 쪽으로 따뜻한 중성색 + 황토 accent 하나로.
   중성색을 분홍 쪽(#faf9f5 계열)으로 두면 Claude 브랜드와 사촌이 된다. 이 도구는
   서드파티 개인 프로젝트라 그렇게 보이면 안 된다. */
:root{
  --bg:#eeefe9;--panel:#ffffff;--border:#d3d6ca;--line:#e3e5dc;--text:#23251d;--dim:#6c6e63;
  --accent:#836313;--on:#2f7a4f;--bad:#c0392b;--off:#62655a;--on-tint:#e6f2ea;--off-tint:#e7e9df;--accent-tint:#f6efd9;--wait:#b45f06;--wait-tint:#fbe8d0;
  --shadow:0 1px 2px rgba(35,37,29,.05),0 1px 6px rgba(35,37,29,.04);
}
:root[data-theme="dark"]{
  --bg:#14150f;--panel:#1c1e17;--border:#3a3d32;--line:#2c2e25;--text:#eceee4;--dim:#8f9284;
  --accent:#e8bb4e;--on:#6bbf8a;--bad:#e5705f;--off:#8f9284;--on-tint:rgba(107,191,138,.13);--off-tint:rgba(143,146,132,.11);--accent-tint:rgba(232,187,78,.14);--wait:#e39a4f;--wait-tint:rgba(227,154,79,.16);
  --shadow:0 1px 2px rgba(0,0,0,.34),0 1px 6px rgba(0,0,0,.26);
}
*{box-sizing:border-box}
body{background:var(--bg);color:var(--text);font:13px/1.5 -apple-system,"SF Pro Text","Pretendard",Inter,sans-serif;margin:0;padding:0;-webkit-font-smoothing:antialiased}
.page{display:flex;align-items:stretch;min-height:100vh}
.main{flex:1;min-width:0;background:var(--panel);display:flex;flex-direction:column}
.body{padding:20px 24px 24px}
.sidebar{flex:0 0 232px;min-width:0;padding:14px 12px;position:sticky;top:0;align-self:flex-start;height:100vh;background:var(--bg);border-right:1px solid var(--border);display:flex;flex-direction:column;gap:14px}
.sb-brand{display:flex;align-items:center;gap:7px;padding:0 4px}
.sb-brand h1{font-size:15px}
.sb-list{display:flex;flex-direction:column;gap:14px;min-width:0;flex:1;overflow-y:auto}
.sb-search{display:flex;align-items:center;gap:7px;border:1px solid var(--border);border-radius:8px;padding:7px 9px;background:var(--panel)}
.sb-search svg{flex-shrink:0;color:var(--dim)}
.sb-search input{border:0;background:transparent;outline:0;font:inherit;font-size:12px;color:var(--text);width:100%}
.sb-search input::placeholder{color:var(--dim)}
.sb-group{display:flex;flex-direction:column;gap:2px}
.sb-label{font-size:11px;font-weight:700;letter-spacing:.04em;text-transform:uppercase;color:var(--dim);padding:4px 8px 2px}
.sb-item{display:flex;align-items:center;gap:8px;padding:7px 8px;border-radius:7px;cursor:pointer;font-size:13px;color:var(--text);position:relative}
.sb-item:hover{background:var(--off-tint)}
.sb-item.active{background:var(--accent-tint);color:var(--accent);font-weight:600}
.sb-item.active::before{content:"";position:absolute;left:-11px;top:6px;bottom:6px;width:3px;border-radius:2px;background:var(--accent)}
.sb-dot{width:6px;height:6px;border-radius:50%;background:var(--on);flex-shrink:0}
.sb-dot.idle{background:var(--dim);opacity:.5}
.sb-name{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1}
.sb-parent{color:var(--dim);font-size:11px;font-weight:400;flex-shrink:0}
.sb-grp{color:var(--dim);font-size:11px;font-weight:400;flex-shrink:0;max-width:80px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.sb-pin{display:none;background:none;border:0;padding:2px;color:var(--dim);cursor:pointer;flex-shrink:0;line-height:0}
.sb-item:hover .sb-pin{display:inline-block}
.sb-item.pinned .sb-pin:not(.sb-rm){display:inline-block;color:var(--accent)}
.sb-item .sb-pin.sb-rm{font-size:13px;line-height:1;color:var(--dim)}
.sb-count{font-weight:400;text-transform:none;letter-spacing:0}
.sb-sum{flex:none;border:1px solid var(--border);border-radius:8px;background:var(--panel);padding:10px 9px;display:flex;flex-direction:column;gap:5px;font-size:12px;font-variant-numeric:tabular-nums}
.sb-sum[hidden]{display:none}
.sb-sum .r{display:flex;justify-content:space-between;gap:6px;white-space:nowrap}
.sb-sum .r>span{flex:none}
.sb-sum .r>b{min-width:0;overflow:hidden;text-overflow:ellipsis;font-size:11px}
.sb-sum .r b{font-weight:600}
.sb-sum .t{font-weight:700}
.sb-sum .t i{display:inline-block;width:6px;height:6px;border-radius:50%;background:var(--on);margin-right:6px;vertical-align:middle}
.sb-sum .f{color:var(--dim);font-size:11px}
.sb-sum .f a{cursor:pointer;color:var(--dim)}
.sb-sum .f a:hover{color:var(--text)}
.sb-empty{font-size:12px;color:var(--dim);padding:6px 8px}
.sb-add{font-size:12px;font-weight:600;color:var(--accent);cursor:pointer;padding:0 8px}
.sb-add:hover{opacity:.75}
@media (max-width:640px){
  .skt-chips{margin-left:0}
  .page{flex-direction:column}
  .sidebar{position:static;flex:none;width:100%;height:auto;padding:16px;border-right:0;border-bottom:1px solid var(--border)}
  .sb-list{overflow:visible;flex:none}
  .top{padding:12px 16px}
  .body{padding:16px}
}
h1{margin:0;font-size:20px;font-weight:600;letter-spacing:-.03em;line-height:1.1;color:var(--text)}
.seg{display:inline-flex;height:28px;border:1px solid var(--border);border-radius:8px;overflow:hidden;font-size:12px;font-weight:600}
.top{display:flex;align-items:center;gap:12px;padding:12px 24px;border-bottom:1px solid var(--border);flex-wrap:wrap}
.crumb{font-size:13px;color:var(--dim);min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.crumb b{color:var(--text);font-weight:600}
.ctl{margin-left:auto;display:flex;gap:8px;align-items:center;flex:none}
.top .seg,#installBtn,.top .btn{height:30px}
.top .btn{border-radius:6px;padding:0 11px}
#tabs{display:inline-flex;border:1px solid var(--border);border-radius:8px;overflow:hidden;height:38px;flex:none}
@media (min-width:1101px){.top{flex-wrap:nowrap;gap:12px 10px}}
@media (max-width:1100px){.top{flex-wrap:wrap}.ctl{flex-wrap:wrap}.crumb{white-space:normal}}
#updateBanner,#oldServiceBanner{margin:12px 24px 0}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));grid-auto-flow:dense;gap:12px}
.card{background:var(--panel);border:1px solid var(--border);box-shadow:var(--shadow);border-radius:8px;padding:14px}
.card.wide{grid-column:1/-1}
.empty{color:var(--dim);font-size:13px;padding:6px 0;display:flex;align-items:center;gap:8px}
.card h2{font-size:11px;color:var(--dim);margin:0 0 10px;font-weight:600;letter-spacing:.09em;text-transform:uppercase}
.note.sub{padding-left:18px}
.lang-opt{display:inline-flex;align-items:center;padding:0 11px;cursor:pointer;color:var(--dim);transition:background .12s,color .12s;font-size:12px}
.lang-opt:hover{color:var(--text)}
.lang-opt.active{background:var(--accent);color:var(--bg)}
.quiet-toggle .lang-opt.active{background:var(--off-tint);color:var(--text)}
.tab-opt{display:flex;align-items:center;padding:0 20px;cursor:pointer;color:#3b3d35;font-size:15px;font-weight:600;transition:background .12s,color .12s}
.tab-opt:not(:last-child){border-right:1px solid var(--border)}
.tab-opt:hover{color:var(--text)}
.tab-opt.active{background:var(--accent);color:var(--bg)}
:root[data-theme="dark"] .tab-opt:not(.active){color:#d2d5c7}
.setup-tools,.wt-panel{border:1px solid var(--border);border-radius:8px;padding:8px 12px;font-size:12px}
.wt-panel summary,.setup-tools summary{cursor:pointer;font-weight:600}
.panel-sub{color:var(--dim);font-weight:400}
.skills-tab{grid-column:1/-1;min-width:0}
.skills-head{display:flex;align-items:center;gap:6px 12px;padding:0 0 12px;flex-wrap:wrap}
.skills-head .loadline{background:none;border:0;padding:0;margin:0;font-size:13px;color:var(--dim)}
.skills-head .loadline-off{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.skt-chips{display:flex;gap:6px;margin-left:auto;flex-wrap:wrap}
.skt-chip{border:1px solid var(--border);border-radius:999px;height:28px;padding:0 11px;display:inline-flex;align-items:center;gap:6px;font-size:12px;font-weight:600;color:var(--text);background:var(--panel);font-family:inherit;cursor:pointer}
.skt-chip b{color:var(--dim);font-weight:600;font-variant-numeric:tabular-nums}
.skt-chip.is-on{background:var(--accent-tint);border-color:var(--accent);color:var(--accent)}
.skt-chip.is-on b{color:var(--accent)}
.skt-panels{display:flex;flex-direction:column;gap:8px;margin-bottom:8px}
.skt-panels .panel-actions{margin:0}
.skt-opts{display:flex;gap:6px 14px;align-items:center;flex-wrap:wrap;font-size:12px;color:var(--dim);margin-bottom:12px}
.skt-opts .link-options{margin:0}
.skt-opts .skt-connect{margin:0 0 0 auto;margin-top:0}
.lk-opt{display:inline-flex;gap:5px;align-items:center;color:var(--text);cursor:pointer}
.lk-opt input{accent-color:var(--accent);margin:0;cursor:pointer}
.skt-wrap{overflow-x:auto}
@media (min-width:1200px){.skt-wrap{overflow:visible}}
table.skt{width:100%;border-collapse:collapse;min-width:880px}
table.skt:not(.ins) th:nth-child(1){width:26%}
table.skt:not(.ins) th:nth-child(5){width:150px;text-align:right}
table.skt:not(.ins) td:nth-child(5){text-align:right}
.tipq{position:relative;display:inline-flex;align-items:center;justify-content:center;width:14px;height:14px;margin-left:5px;border:1px solid var(--dim);border-radius:50%;font-size:11px;font-weight:600;line-height:1;color:var(--dim);cursor:help;vertical-align:middle;text-transform:none;letter-spacing:0;white-space:normal;outline:0}
.tipq:focus-visible{border-color:var(--accent);color:var(--accent)}
.tipb{display:none;position:absolute;top:calc(100% + 8px);left:-12px;z-index:30;width:300px;box-sizing:border-box;background:#23251d;color:#f4f5ee;font-size:12px;font-weight:400;line-height:1.5;border-radius:8px;padding:9px 11px;box-shadow:0 6px 18px rgba(0,0,0,.25);text-align:left;word-break:keep-all;overflow-wrap:break-word;cursor:default}
.tipb::before{content:"";position:absolute;top:-4px;left:15px;width:8px;height:8px;background:#23251d;transform:rotate(45deg)}
.tipq:hover .tipb,.tipq:focus-within .tipb{display:block}
.tipq.r .tipb{left:auto;right:-12px}
.tipq.r .tipb::before{left:auto;right:15px}
.skt th{font-size:11px;font-weight:600;color:var(--dim);text-align:left;padding:8px 10px;border-bottom:1px solid var(--border);white-space:nowrap}
.skt th:nth-child(1){width:30%}.skt th:nth-child(2){width:8%}.skt th:nth-child(4){width:150px}.skt th:nth-child(5){width:60px}
.skt td{padding:9px 10px;border-bottom:1px solid var(--line);vertical-align:middle}
.skt tr.clickable{cursor:pointer}
.skt tr.clickable:hover td{background:var(--off-tint)}
.skt tr.skt-grp td{background:var(--bg);font-size:11px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:var(--dim);padding:6px 10px}
.skt td.skt-indent{padding-left:28px}
.skt tr.skt-help td{padding:0 10px;border-bottom:0}
.skt tr.skt-help .help-box{margin:0 0 8px}
.skt .skt-tok{text-align:right}
td.skt-tok{font-size:12px;color:var(--dim);font-variant-numeric:tabular-nums;white-space:nowrap}
.skt-name{font-weight:600;color:var(--text);overflow-wrap:anywhere}
.skt-name.skt-child{font-weight:500}
.skt-gtag{font-size:11px;color:var(--accent);font-weight:600;margin-left:6px}
.skt-sub{font-size:12px;color:var(--dim);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:250px}
.skt-desc{display:flex;gap:4px}
.skt-desc>span:first-child{overflow:hidden;text-overflow:ellipsis;min-width:0}
.skt-more{color:var(--accent);flex:none}
.skt-ag{display:flex;gap:8px;flex-wrap:nowrap}
.skt-a{display:inline-flex;align-items:center;gap:4px;font-size:11px;color:var(--text);white-space:nowrap}
.skt-a i{width:6px;height:6px;border-radius:50%;background:var(--on);display:inline-block}
.skt-a.no{color:var(--dim);opacity:.6}
.skt-a.no i{background:var(--border)}
.skt-a.partial{text-decoration:underline dotted;text-underline-offset:2px;cursor:help}
.skt-seg{display:inline-flex;border:1px solid var(--border);border-radius:6px;overflow:hidden;height:26px}
.skt-seg button{border:0;border-right:1px solid var(--border);background:var(--panel);color:var(--dim);font-size:11px;font-weight:600;padding:0 9px;font-family:inherit;cursor:pointer;white-space:nowrap}
.skt-seg button:last-child{border-right:0}
.skt-seg button:disabled{cursor:not-allowed;opacity:.5}
.skt-seg button.is-on{background:var(--on-tint);color:var(--on);cursor:default}
.skt-seg button.is-on.m{background:var(--accent-tint);color:var(--accent)}
.skt-seg button.is-on.x{background:var(--off-tint);color:var(--off)}
.skt-seg button.busy,.skt-sw.busy{opacity:.4;cursor:wait}
.skt-sw{width:30px;height:18px;border-radius:999px;background:var(--border);position:relative;display:inline-block;border:0;padding:0;cursor:pointer;vertical-align:middle}
.skt-sw::after{content:"";position:absolute;top:2px;left:2px;width:14px;height:14px;border-radius:50%;background:var(--panel)}
.skt-sw.is-on{background:var(--on)}
.skt-sw.is-on::after{left:14px}
.skt-fixed{font-size:11px;color:var(--dim);border:1px dashed var(--dim);border-radius:6px;padding:4px 9px;white-space:nowrap;background:transparent;font-family:inherit;cursor:pointer}
.skills-head h1 .ins-sub{font-size:13px;color:var(--dim);font-weight:400;margin-left:8px;letter-spacing:0}
.ins-tip{margin:0 0 16px;border:1px solid var(--border);border-radius:8px;padding:10px 14px;background:var(--bg);display:flex;flex-wrap:wrap;gap:4px 14px;align-items:baseline;line-height:1.6;font-size:12px;color:var(--dim)}
.ins-tip b{flex:none;color:var(--text);font-weight:600;white-space:nowrap}
.ins-tip .ins-body{flex:1 1 420px;min-width:0;text-align:left;word-break:keep-all;overflow-wrap:break-word}
.ins-tip .ins-warn{flex:none;margin-left:auto;color:var(--bad);white-space:nowrap}
.skt.ins th:nth-child(1){width:44%}.skt.ins th:nth-child(2){width:auto}.skt.ins th:nth-child(3){width:180px}.skt.ins th:nth-child(4){width:80px}.skt.ins th:nth-child(5){width:120px}.skt.ins th:nth-child(6){width:44px}
.ins .ins-r{text-align:right}
.ins tr.ins-box td{padding:0;border-bottom:0}
.ins-path{font-family:ui-monospace,"SF Mono",Menlo,monospace;font-size:12px;color:var(--text);overflow-wrap:anywhere}
.ins-path.sub{color:var(--dim)}
.ins-path .l{color:var(--dim);opacity:.6;margin-right:6px}
.ins-dim{font-size:11px;color:var(--dim);font-family:-apple-system,"SF Pro Text","Pretendard",Inter,sans-serif}
.ins-desc{max-width:420px;margin-top:2px}
.ins-grp-x{font-weight:400;text-transform:none;letter-spacing:0}
.ins-st{display:inline-flex;align-items:flex-start;gap:5px;font-size:12px;line-height:1.4}
.ins-ref{white-space:nowrap}
.ins-st i{width:6px;height:6px;border-radius:50%;background:var(--on);display:inline-block;flex:none;margin-top:5px}
.ins-st.ref i{background:var(--dim);opacity:.6}
.ins-st.miss i{background:var(--bad)}
.ins-ic{border:1px solid var(--border);background:var(--panel);border-radius:6px;width:28px;height:26px;color:var(--dim);font-family:inherit;font-size:12px;cursor:pointer}
.ins-ic:hover{color:var(--text);border-color:var(--dim)}
.panel-actions,.link-options{display:flex;align-items:center;flex-wrap:wrap;gap:8px 12px;margin:0 0 12px}
.link-options{font-size:12px;color:var(--dim)}
.toolbar-end{margin-left:auto}
.setup-tools summary{cursor:pointer;font-weight:600}
.setup-skills{max-height:300px;overflow:auto}
.setup-skill-path{font-size:12px;color:var(--dim);overflow-wrap:anywhere}
.setup-form{display:grid;gap:8px;max-width:560px;margin:8px 0}
.setup-choice{display:block}
.setup-form fieldset{border:1px solid var(--border);margin:0}
.setup-form input[type=text],.setup-form textarea{width:100%;box-sizing:border-box;color:var(--text);background:var(--bg);border:1px solid var(--border);padding:6px}
.section-label{margin:12px 0 6px;font-size:12px}
.gc-head{display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:6px}
.gc-ctl{margin-left:auto;display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.gc-lead{margin:0 0 16px;font-size:12px;color:var(--dim);max-width:720px}
.gc-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}
@media (max-width:900px){.gc-grid{grid-template-columns:minmax(0,1fr)}}
.gc{border:1px solid var(--border);border-radius:8px;background:var(--panel);display:flex;flex-direction:column;min-width:0}
.gc.cur{border-color:var(--accent);box-shadow:0 0 0 2px var(--accent-tint)}
.gc-h{display:flex;align-items:center;gap:6px 10px;flex-wrap:wrap;padding:12px 14px;border-bottom:1px solid var(--line)}
.gc-h h3{margin:0;font-size:15px;font-weight:700;overflow-wrap:anywhere}
.gc-pill{font-size:11px;font-weight:600;border-radius:999px;padding:2px 8px;background:var(--accent-tint);color:var(--accent)}
.gc-pill.off{background:var(--off-tint);color:var(--off)}
.gc-pill.ok{background:var(--on-tint);color:var(--on)}
.gc-btns{margin-left:auto;display:flex;gap:6px;flex-wrap:wrap}
.gc-b{border:1px solid var(--border);background:var(--panel);color:var(--text);border-radius:6px;height:26px;padding:0 9px;font-size:11px;font-weight:600;font-family:inherit;cursor:pointer;white-space:nowrap}
.gc-b:hover{border-color:var(--dim)}
.gc-b.p{border-color:var(--accent);background:var(--accent);color:var(--bg)}
.gc-b.gc-lg{height:30px;padding:0 11px;font-size:12px}
.gc-b.gc-bs{height:22px;padding:0 6px}
.gc-b.busy{opacity:.4;cursor:wait}
.gc-b:disabled,.gc-mi:disabled{opacity:.5;cursor:not-allowed}
.gc-menu-wrap{position:relative;display:inline-block}
.gc-menu{position:absolute;right:0;top:calc(100% + 4px);z-index:10;min-width:240px;display:flex;flex-direction:column;background:var(--panel);border:1px solid var(--border);border-radius:8px;box-shadow:var(--shadow);padding:4px}
.gc-menu[hidden]{display:none}
.gc-mi{border:0;background:transparent;color:var(--text);text-align:left;font-size:12px;font-weight:600;font-family:inherit;padding:7px 10px;border-radius:6px;cursor:pointer}
.gc-mi:hover:not(:disabled),.gc-mi:focus-visible{background:var(--off-tint)}
.gc-disk{padding:8px 14px;border-bottom:1px solid var(--line);font-size:12px;color:var(--dim);display:flex;gap:6px 10px;flex-wrap:wrap;align-items:center}
.gc-disk b{color:var(--text);font-weight:600}
.gc-miss{color:var(--bad)}
.gc-body{padding:6px 14px 10px;display:flex;flex-direction:column}
.gc-m{display:flex;align-items:center;gap:8px;padding:7px 0;border-bottom:1px solid var(--line);font-size:13px;flex-wrap:wrap}
.gc-m:last-of-type{border-bottom:0}
.gc-empty{color:var(--dim);font-size:12px}
.gc-dot{width:6px;height:6px;border-radius:50%;flex:none;cursor:default}
.gc-dot.on{background:var(--on)}.gc-dot.off{background:var(--dim);opacity:.5}
.gc-mn{overflow-wrap:anywhere;min-width:0}
.gc-k{font-size:11px;color:var(--dim);border:1px solid var(--border);border-radius:4px;padding:0 5px;line-height:16px;white-space:nowrap}
.gc-mr{margin-left:auto;display:flex;align-items:center;gap:8px;flex-wrap:wrap;justify-content:flex-end}
.gc-src{font-size:11px;color:var(--dim);white-space:nowrap}
.gc-x{border:0;background:transparent;color:var(--dim);font-size:15px;line-height:1;padding:2px 4px;font-family:inherit;cursor:pointer}
.gc-x:hover{color:var(--bad)}
.gc-add{margin-top:6px;width:100%;border:1px dashed var(--border);border-radius:6px;height:30px;color:var(--dim);font-size:12px;padding:0 10px;background:var(--panel);font-family:inherit}
.gc-note{font-size:11px;color:var(--dim);padding-top:6px;line-height:1.65}
.gc>.sub{padding:8px 14px 12px;border-top:1px solid var(--line)}
.gc-new{border:1px dashed var(--border);border-radius:8px;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:8px;padding:28px;color:var(--dim);font-size:12px;min-height:200px;text-align:center}
.gc-plus{font-size:20px;color:var(--dim);opacity:.7}
.loadline.loadline-off{background:transparent;border-color:transparent;padding-left:0;padding-right:0}
.loadline-off .note{margin-top:2px}
.help-box{margin:2px 0 8px;font-size:11px}
.note{color:var(--dim);font-size:12px;margin-top:6px;line-height:1.65;text-wrap:pretty}
.clickable{cursor:pointer}
span.clickable:hover{color:var(--accent)}
.content{white-space:pre-wrap;word-break:break-word;background:var(--bg);border:1px solid var(--border);border-radius:10px;padding:12px;margin:6px 0 10px;font-family:ui-monospace,"SF Mono",Menlo,monospace;font-size:12px;max-height:360px;overflow:auto;display:none}
.content.open{display:block}
.badge{background:var(--accent);color:var(--bg);padding:3px 10px;border-radius:999px;font-size:12px;font-weight:600}
.dim{color:var(--dim);font-size:13px}
.loadline{font-size:13px;color:var(--text);background:var(--off-tint);border:1px solid var(--border);
  border-radius:6px;padding:8px 11px;margin:2px 0 10px;cursor:help;line-height:1.6;font-variant-numeric:tabular-nums}
.warn{margin-left:8px;padding:1px 7px;border-radius:4px;font-size:11px;font-weight:600;
  background:var(--off-tint);color:var(--text);cursor:help;white-space:nowrap;vertical-align:middle}
.comp{color:var(--dim);font-size:11px;white-space:nowrap;cursor:help;font-variant-numeric:tabular-nums;
  font-family:ui-monospace,"SF Mono",Menlo,monospace;border-bottom:1px dotted var(--border)}
.comp:hover{color:var(--text);border-bottom-color:var(--dim)}
.tooltag{border:1px solid var(--border);color:var(--dim);padding:1px 7px;border-radius:999px;font-size:11px;white-space:nowrap;margin-left:8px}
.tag{font-size:11px;color:var(--dim);white-space:nowrap;font-variant-numeric:tabular-nums}
.mono{font-family:ui-monospace,"SF Mono",Menlo,monospace}
.card-action{font-size:12px;font-weight:600;color:var(--accent);cursor:pointer;white-space:nowrap}
.card-action:hover{opacity:.75}
.btn{border:1px solid var(--border);color:var(--text);background:transparent;border-radius:4px;
  padding:4px 10px;font-size:12px;font-weight:600;cursor:pointer;white-space:nowrap}
.btn:hover{background:var(--off-tint);border-color:var(--dim)}
.btn-on{border-color:var(--on);color:var(--on);background:var(--on-tint)}
.btn-on:hover{background:var(--on);border-color:var(--on);color:var(--panel)}
#ts{color:var(--dim);font-size:11px;margin-top:16px;display:flex;align-items:center;gap:8px}
#period{background:transparent;color:var(--dim);border:1px solid var(--border);border-radius:4px;
  padding:1px 4px;font-size:11px;font-family:inherit;cursor:pointer}
#period:hover{color:var(--text)}
#installWrap{position:relative}
#installBtn{background:transparent;color:var(--dim);border:1px solid var(--border);
  border-radius:6px;padding:0 11px;font-size:12px;font-weight:600;white-space:nowrap;
  font-family:inherit;cursor:pointer}
#installBtn:hover{color:var(--text);border-color:var(--accent)}
#installPop{display:none;position:absolute;top:calc(100% + 6px);right:0;z-index:10;width:230px;
  background:var(--panel);border:1px solid var(--border);border-radius:8px;box-shadow:var(--shadow);
  padding:10px 12px;font-size:12px;line-height:1.6;color:var(--text)}
#installPop.open{display:block}
.ov-head{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:10px 12px;margin-bottom:16px}
.ov-head h2{font-size:20px;font-weight:700;color:var(--text);margin:0;letter-spacing:-.02em;text-transform:none;overflow-wrap:anywhere}
.ov-page{grid-column:1/-1}
.ov-head>div:first-child{min-width:0;flex:1}
.ov-pr{display:flex;align-items:center;gap:8px;min-width:0}
.ov-path{font-size:12px;color:var(--dim);font-family:ui-monospace,"SF Mono",Menlo,monospace;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:0}
.ov-br{flex:none;font-size:11px;color:var(--dim);border:1px solid var(--border);border-radius:999px;padding:1px 8px;white-space:nowrap}
.ov-stats{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin-bottom:16px}
.wtb-page{grid-column:1/-1;min-width:0}
.wtb-head{display:flex;align-items:center;gap:8px 12px;flex-wrap:wrap;padding:0 0 12px}
.wtb-head .skt-chips,.wtb-head .wtb-fold{margin-left:auto}
.wtb-head .wtb-fold+.skt-seg,.wtb-head .wtb-fold+.wtb-fold{margin-left:0}
.wtb-head .skt-seg{margin-left:auto}
.wtb-fold{border:0;background:none;padding:0;font:inherit;font-size:11px;color:var(--dim);cursor:pointer}
.wtb-fold:hover{color:var(--text)}
table.wtb{width:100%;border-collapse:collapse;min-width:420px}
.wtb th{font-size:11px;font-weight:600;color:var(--dim);text-align:left;padding:8px 10px;border-bottom:1px solid var(--border);white-space:nowrap}
.wtb td{padding:10px;border-bottom:1px solid var(--line);vertical-align:top;overflow-wrap:break-word}
.wtb tr{cursor:pointer}
.wtb tr:hover td:not(.wtb-wt){background:var(--off-tint)}
.wtb tr.sel td:not(.wtb-wt){background:var(--accent-tint)}
.wtb tr.end td:not(.wtb-wt){color:var(--dim)}
.wtb td.wtb-wt{border-right:1px solid var(--line);background:var(--bg);width:min(210px,30%)}
.wtb-br{font-size:15px;font-weight:700;letter-spacing:-.01em;overflow-wrap:break-word}
.wtb-path{font-size:11px;color:var(--dim);overflow-wrap:anywhere}
.wtb-task{font-weight:700;font-size:13px}.wtb-task.no{font-weight:500;color:var(--dim)}
.wtb-ag{display:flex;align-items:center;gap:7px;font-size:12px;margin-top:2px;flex-wrap:wrap}
.wtb-ag b{font-weight:600}
.wtb-sd{width:7px;height:7px;border-radius:50%;display:inline-block;flex:none;box-sizing:border-box}
.wtb-sd.w{background:var(--on)}.wtb-sd.a{background:var(--wait);border-radius:0;width:9px;height:8px;clip-path:polygon(50% 0,100% 100%,0 100%)}.wtb-sd.i{border:1.5px solid var(--dim)}.wtb-sd.e{border-radius:1px;background:var(--dim);opacity:.6}.wtb-sd.u{border:1px dashed var(--dim)}.wtb-sd.new{opacity:1;position:relative}.wtb-sd.new::after{content:'';position:absolute;left:50%;top:50%;width:13px;height:13px;margin:-6.5px 0 0 -6.5px;box-sizing:border-box;border-radius:50%;border:1.5px solid var(--accent)}
.wtb-toasts{position:fixed;right:16px;bottom:16px;z-index:50;display:flex;flex-direction:column;gap:8px;max-width:min(360px,calc(100vw - 32px))}
.wtb-toast{font:inherit;font-size:13px;font-weight:600;text-align:left;border:1px solid var(--wait);border-left-width:4px;background:var(--panel);color:var(--text);border-radius:8px;padding:10px 12px;box-shadow:0 4px 14px rgba(0,0,0,.18);cursor:pointer;overflow-wrap:anywhere}
.wtb-legend{display:flex;flex-wrap:wrap;gap:4px 12px;font-size:11px;color:var(--dim);margin:-4px 0 8px}.wtb-legend span{display:inline-flex;align-items:center;gap:5px}
.wtb-unseen{display:inline-flex;align-items:center;gap:6px;font-size:12px;font-weight:600;color:var(--accent);padding:0 4px}
.wtb-unseen b{font-variant-numeric:tabular-nums}
.wtb-trail{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.wtb-tr{font-size:12px;font-weight:600;border-radius:999px;padding:2px 10px;border:1px solid var(--border);color:var(--dim);background:var(--panel)}
.wtb-tr.done{border-color:var(--on);color:var(--on);background:var(--on-tint)}
.wtb-tr.cur{border-color:var(--accent);color:var(--panel);background:var(--accent)}
.wtb-ar,.wtb-note{color:var(--dim);font-size:11px}
.wtb-nosig{font-size:12px;color:var(--dim);border:1px dashed var(--dim);border-radius:6px;padding:5px 9px;display:inline-block}
.wtb tr.wtb-subrow td:not(.wtb-wt){padding-top:4px;padding-bottom:6px;font-size:12px;color:var(--dim)}
.wtb-subrow .wtb-task{font-size:12px;font-weight:600;color:var(--text);padding-left:14px}
.wtb-subrow .wtb-ag{padding-left:28px;font-size:11px}
.wtb-subrow .wtb-tr{font-size:11px;padding:1px 8px}
.wtb-subrow .wtb-fold{padding-left:14px}
.wtb-page>.wtb-fold{display:block;margin-top:10px}
.wtb-idle{display:flex;flex-direction:column;gap:4px;margin-top:8px;font-size:12px}
.wtb-idle>div{display:flex;gap:10px;align-items:baseline}
.wtb-dia{overflow-x:auto}
.wtb-dia svg{display:block;width:100%;min-width:900px;height:auto}
.wtb-dia text{fill:var(--text);font-size:12px}
.wtb-dia .hd{font-size:11px;font-weight:700;fill:var(--dim);letter-spacing:.06em}
.wtb-dia .lane{fill:var(--bg)}.wtb-dia .hit{fill:transparent}.wtb-dia .sel{fill:var(--accent-tint)}
.wtb-dia .row{cursor:pointer}
.wtb-dia .br,.wtb-dia .task{font-size:13px;font-weight:700}.wtb-dia .task.no{font-weight:500;fill:var(--dim)}
.wtb-dia .pt{font-size:11px;fill:var(--dim)}
.wtb-dia .tick{stroke:var(--line)}
.wtb-dia .dot.w{fill:var(--on)}.wtb-dia .dot.a{fill:var(--wait)}.wtb-dia .dot.i{fill:var(--panel);stroke:var(--dim);stroke-width:1.5}.wtb-dia .dot.e{fill:var(--dim);opacity:.6}.wtb-dia .dot.u{fill:var(--panel);stroke:var(--dim);stroke-dasharray:2 2}.wtb-dia .dot.new{opacity:1}.wtb-dia .ring{fill:none;stroke:var(--accent);stroke-width:1.5}
.wtb-dia .bar.done{fill:var(--on-tint);stroke:var(--on)}.wtb-dia .lbl.done,.wtb-dia .clip.done{fill:var(--on)}
.wtb-dia .bar.cur{fill:var(--accent);stroke:var(--accent)}.wtb-dia .lbl.cur,.wtb-dia .clip.cur{fill:var(--panel)}
.wtb-dia .bar.wait{fill:url(#wtb-hatch);stroke:var(--wait)}.wtb-dia .lbl.wait,.wtb-dia .clip.wait{fill:var(--wait)}
.wtb-dia .bar.none{fill:transparent;stroke:var(--dim);stroke-opacity:.6;stroke-dasharray:4 3}.wtb-dia .lbl.none,.wtb-dia .clip.none{fill:var(--dim)}
.wtb-dia .bar.unk{fill:transparent;stroke:var(--dim);stroke-opacity:.5;stroke-dasharray:1 3}.wtb-dia .lbl.unk,.wtb-dia .clip.unk{fill:var(--dim)}
.wtb-dia .h1{fill:var(--wait-tint)}.wtb-dia .h2{fill:var(--wait);opacity:.4}
.wtb-dia .lbl{font-weight:600;text-anchor:middle;pointer-events:none}.wtb-dia .lbl.sm{font-size:11px}
.wtb-dia .lbl.out{fill:var(--text);text-anchor:start}.wtb-dia .lbl.out.left{text-anchor:end}
.wtb-dia .conn{fill:none;stroke:var(--dim);stroke-width:1.4}
.wtb-dia .now{stroke:var(--accent);stroke-width:2}.wtb-dia .nowt{fill:var(--accent);font-weight:600;text-anchor:end}
.wtb-det{margin-top:16px;border:1px solid var(--border);border-radius:8px;background:var(--bg);padding:14px 16px;display:flex;flex-direction:column;gap:10px}
.wtb-det h2{margin:0;font-size:13px;font-weight:700;color:var(--text);overflow-wrap:anywhere}
.wtb-log{display:flex;flex-direction:column}
.wtb-lr{display:grid;grid-template-columns:96px minmax(0,1fr);gap:6px 14px;border:1px solid var(--border);background:var(--panel);padding:10px 12px;margin-top:-1px;position:relative}
.wtb-lr:first-child{border-radius:8px 8px 0 0;margin-top:0}.wtb-lr:last-child{border-radius:0 0 8px 8px}.wtb-lr:only-child{border-radius:8px}
.wtb-lr.cur{border-color:var(--accent);background:var(--accent-tint);z-index:1}
.wtb-lr.flash{animation:wtb-flash 1.6s ease-out;z-index:2}
@keyframes wtb-flash{from{box-shadow:0 0 0 3px var(--accent)}to{box-shadow:0 0 0 3px transparent}}
.wtb-dia .bar{cursor:pointer}
.wtb-dia .gap,.wtb-dia .gap-bg{pointer-events:none}.wtb-dia .gap-bg rect{fill:var(--bg)}.wtb-dia .gap path{fill:none;stroke:var(--dim);stroke-opacity:.6}.wtb-dia .gap text{font-weight:600}
.wtb-when{font-size:12px;font-variant-numeric:tabular-nums;display:flex;flex-direction:column;gap:2px}.wtb-when span{color:var(--dim);font-size:11px}
.wtb-lb{display:flex;flex-direction:column;gap:6px;min-width:0}
.wtb-lh{display:flex;align-items:center;gap:8px;flex-wrap:wrap}.wtb-lh b{font-size:13px;overflow-wrap:anywhere}
.wtb-reads{display:flex;flex-wrap:wrap;gap:6px}
.wtb-sl{font-size:12px;color:var(--dim);overflow-wrap:anywhere}
@media (max-width:760px){.wtb-lr{grid-template-columns:minmax(0,1fr)}.wtb-when{flex-direction:row;gap:8px}}
.wtb-f{display:inline-flex;font-size:12px;border-radius:6px;padding:2px 8px;border:1px solid var(--accent);background:var(--accent-tint);color:var(--text);width:max-content;max-width:100%;overflow-wrap:anywhere}
.ov-st{border:1px solid var(--border);border-radius:8px;padding:12px 14px;display:flex;flex-direction:column;gap:2px;min-width:0}
.ov-l{font-size:11px;color:var(--dim);font-weight:600;letter-spacing:.04em;text-transform:uppercase}
.ov-v{font-size:20px;font-weight:700;letter-spacing:-.02em;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.ov-v small{font-size:13px;color:var(--dim);font-weight:400}
.ov-d{font-size:12px;color:var(--dim)}
.ov-d a{font-weight:600;color:var(--accent)}
.ov-bad{color:var(--bad);font-weight:600}
.ov-two{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}
@media (max-width:900px){.ov-stats{grid-template-columns:repeat(2,minmax(0,1fr))}.ov-two{grid-template-columns:minmax(0,1fr)}}
.ov-box{border:1px solid var(--border);border-radius:8px;min-width:0}
.ov-bh{display:flex;align-items:center;gap:8px;padding:10px 14px;border-bottom:1px solid var(--line)}
.ov-bh h2{margin:0;font-size:15px;font-weight:700;color:var(--text);letter-spacing:normal;text-transform:none}
.ov-bh .r{margin-left:auto;font-size:11px;color:var(--dim)}
.ov-row,.ov-todo{display:flex;align-items:center;gap:10px;padding:9px 14px;border-bottom:1px solid var(--line);font-size:13px;min-width:0}
.ov-todo{padding:10px 14px}
.ov-box>.ov-todo:last-child,.ov-box>div:last-child>:last-child{border-bottom:0}
.ov-row time{margin-left:auto;font-size:11px;color:var(--dim);white-space:nowrap;font-variant-numeric:tabular-nums}
.ov-s{color:var(--dim);font-size:12px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0}
.ov-ev{font-size:12px;color:var(--dim)}
.ov-evl{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ov-ev.open .ov-evl{white-space:normal;overflow-wrap:anywhere}
.ov-ex{padding:0 14px 10px;border-bottom:1px solid var(--line);font-size:11px}
.ov-todo .b{margin-left:auto}
.ov-todo .t{min-width:0;overflow-wrap:anywhere}
.ov-todo.ok .t,.ov-dim{color:var(--dim)}
.ov-i{width:8px;height:8px;border-radius:50%;background:var(--bad);flex:none}
.ov-i.ok{background:var(--on)}
.activity-commands{white-space:pre-wrap;overflow-wrap:anywhere;font-size:11px}
</style></head><body>
<div class="page">
<aside class="sidebar" id="sidebar">
  <div class="sb-brand">
    <svg width="18" height="18" viewBox="0 0 96 96" aria-hidden="true" style="flex-shrink:0">
      <defs><clipPath id="hullMark"><circle cx="48" cy="48" r="23"/></clipPath></defs>
      <rect x="25" y="52" width="46" height="22" fill="var(--accent)" clip-path="url(#hullMark)"/>
      <circle cx="48" cy="48" r="23" fill="none" stroke="currentColor" stroke-width="6"/>
      <line x1="15" y1="52" x2="81" y2="52" stroke="currentColor" stroke-width="6" stroke-linecap="round"/>
    </svg>
    <h1>Agent HUD</h1>
  </div>
  <label class="sb-search"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><circle cx="11" cy="11" r="7"/><path d="M21 21l-4.3-4.3"/></svg><input id="sbSearchInput"></label>
  <div class="sb-list"></div>
  <section class="sb-sum" id="sbSummary" hidden></section>
</aside>
<main class="main">
<div class="note" id="updateBanner" style="display:none"></div>
<div class="note" id="oldServiceBanner" style="display:none"></div>
<header class="top">
  <span class="crumb" id="crumb"></span>
  <div id="tabs" role="tablist"></div>
  <span id="viewSeg"></span>
  <span class="ctl">
    <span id="topCopy"></span>
    <span id="installWrap">
      <button id="installBtn"></button>
      <div id="installPop"></div>
    </span>
    <span id="langToggle" class="seg">
      <span id="langEn" class="lang-opt">EN</span><span id="langKo" class="lang-opt">한국어</span>
    </span>
    <span id="themeToggle" class="seg quiet-toggle">
      <span id="themeLight" class="lang-opt">☀</span><span id="themeDark" class="lang-opt">☾</span>
    </span>
  </span>
</header>
<div class="body">
<div class="grid" id="app"></div>
<div style="max-width:920px;margin-top:16px"><a id="fbLink" class="card-action" href="#" target="_blank" rel="noopener"></a></div>
<div id="ts"><span id="tsText"></span><select id="period" title=""></select></div>
</div>
</main>
</div>
<script>
const T = {
  en: {
  wt_title: 'Share to worktrees',

  wt_root_only: 'Select a checkout root to apply.',
  wt_query_failed: 'Worktree list unavailable.',
  wt_skills: 'Skills to share', wt_targets: 'Saved worktree setup',
  wt_preview: 'Preview', wt_apply: 'Add missing skills',
  wt_auto_on: 'Auto-apply to new worktrees', wt_auto_off: 'Turn off auto-apply',



  wt_confirm: 'Add only missing skills at the paths in this preview? Conflicts and existing files are kept. The target is checked again before writing.',
  wt_claude_impact: 'Creating .claude/skills can change which skills Claude Code reads from a worktree.',
  wt_auto_confirm: 'Save this selection as the repository default for future worktrees? Existing worktrees are unchanged. No skills are deleted.',
  wt_override_confirm: 'Save this worktree’s automatic application choice? A custom choice uses the skills and directories selected above. Existing skills are kept.',
  wt_inherit: 'Repository default', wt_exclude: 'Exclude from automatic application', wt_custom: 'Use selection above',
  wt_saved: 'Saved', wt_unavailable: 'Unavailable or unchecked', wt_detached: 'detached HEAD',
  wt_preview_needed: 'Preview required',
  wt_created: 'Added', wt_linked: 'Connected', wt_original: 'Source folder',
  wt_missing: 'Missing', wt_broken: 'Broken link', wt_conflict: 'Different source',
  wt_occupied: 'Existing file or folder', wt_blocked: 'Linked or inaccessible directory',
  wt_source_missing: 'Source unavailable', wt_choose: 'Choose at least one skill, directory and worktree.',
  wt_applied_at: at => `Last automatic application: ${new Date(at*1000).toLocaleString()}`,

  wt_detail: 'Details', wt_skill_col: 'Skill', wt_source_detail: 'Source path',

    headline_title: 'Read at session start', crumb_project: 'Projects', crumb_group: 'Applied group', sb_sum_more: 'Details',
    headline_none: 'No startup context',
    hl_instr: n => `${n} instruction${n === 1 ? '' : 's'}`, hl_skills: n => `${n} skill${n === 1 ? '' : 's'}`,
    hl_tok: n => `about ${n.toLocaleString()} tokens`, hl_tok_na: 'Tokens unmeasured',
    title_activity: 'Overview', overview_no_group: 'None applied',
    ov_agents: 'Agents in this folder', ov_todo: 'To tidy in this folder', ov_count: n => `${n} item${n === 1 ? '' : 's'}`,
    ov_apply: (n, g) => `Apply “${g}” to ${n} worktree${n === 1 ? '' : 's'}`, ov_branch: 'branch', ov_more: n => `+${n} more`,
    ov_t_group: 'Applied group', ov_t_load: 'Read at session start', ov_t_skills: 'Always-on skills', ov_t_ins: 'Instruction files',
    ov_grp_sub: (p, s) => `Plugins ${p} · Skills ${s}`, ov_grp_link: 'View groups',
    ov_load_sub: cx => 'Claude Code basis' + (cx === null ? '' : ` · Codex about ${cx.toLocaleString()}`),
    ov_skills_sub: (m, o) => `Name only ${m} · Excluded ${o}`, ov_skills_link: 'View skills',
    ov_ins_related: n => ` + ${n} related`, ov_ins_sub: n => `Missing ${n}`, ov_ins_link: 'View instructions',
    ov_st_work: 'Working', ov_st_idle: 'Idle', ov_st_off: 'Not connected', ov_expand: 'Expand', ov_collapse: 'Collapse',
    ov_todo_ins: n => `${n} instruction file${n === 1 ? ' is' : 's are'} missing.`, ov_todo_ins_ok: 'All instruction files exist', ov_howto: 'How to create',
    ov_todo_codex: n => `${n} Codex plugin skill${n === 1 ? '' : 's'} can't be switched here.`, ov_todo_codex_ok: 'No Codex plugin skills',
    ov_todo_link_ok: names => `${names} linked`, ov_todo_link_off: names => `${names} not linked`, ov_link_go: 'Link settings',
    overview_group_partial: 'Partially applied', overview_group_applied: 'Applied', activity_unavailable: 'Activity unavailable',
    activity_project: 'Select a project', activity_unconnected: 'Disconnected', activity_connect: 'Connect',
    activity_connection: 'Connection commands', activity_settings: 'Connection', activity_guide: 'Setup guide',
    activity_empty: 'No activity yet', activity_children: n => n + (n === 1 ? ' subagent' : ' subagents'),
    activity_recent: 'Recent', activity_tool_kinds: {shell:'Shell', read:'Read', edit:'Edit', search:'Search', skill:'Skill', agent:'Agent'},
    activity_tools: n => n + (n === 1 ? ' tool call' : ' tool calls'),
    activity_states: {unknown:'Status unknown', session_started:'Session started', working:'Working', model_started:'Calling model', model_finished:'Model call ended',
      tool_started:'Running a tool', tool_requested:'Tool requested', approval_requested:'Approval requested', turn_ended:'Turn ended',
      session_ended:'Session ended', skill_invoked:'Skill invoked', instruction_loaded:'Instruction loaded',
      skill_read:'Skill file read'},
    title_groups: 'Groups', title_instructions: 'Instructions', title_skills: 'Skills',
    title_worktrees: 'Worktrees', wtb_list: 'List', wtb_diagram: 'Diagram',
    wtb_title: 'Worktrees · sessions · stages', wtb_diagram_title: 'Over time', wtb_axis: 'Worktree · session · subagent',
    wtb_chip_all: 'All', wtb_chip_working: 'Working', wtb_chip_approval: 'Awaiting approval', wtb_chip_none: 'Undeclared',
    wtb_col_wt: 'Worktree', wtb_col_session: 'Session · task', wtb_col_stage: 'Stage',
    wtb_no_task: 'Task not declared', wtb_done: 'done', wtb_sub: 'subagent', wtb_now: 'now', wtb_before: 'Before declaring',
    wtb_st_approval: 'Awaiting approval', wtb_st_ended: 'Ended', wtb_reads: 'Read in each stage',
    wtb_empty: 'No sessions observed in this project in the last 24 hours',
    wtb_ranges: {600: '10 min', 3600: '1 hour', 10800: '3 hours', 21600: '6 hours', 86400: '24 hours'},
    wtb_min: m => `${m} min`, wtb_hr: h => `${h} h`,
    wtb_for: d => d,
    wtb_invoked: s => `${s} invoked`,
    wtb_read: s => `${s} read`,
    wtb_idle: (n, open) => `${n} worktree${n === 1 ? '' : 's'} without sessions ${open ? '▾' : 'folded ▸'}`,
    wtb_ended: (n, m, k, open) => `Ended sessions ${n}${m ? ` · no news ${m}` : ''}${k ? ` · unseen ${k}` : ''} · ${open ? 'shown ▾' : 'folded ▸'}`,
    wtb_st_unknown: d => `No news · ${d}`,
    wtb_unknown_tip: 'No news for over 15 min — ended, or a long task is running',
    wtb_unseen: 'Unseen', wtb_unseen_tip: 'Newly finished · not seen yet',
    wtb_sub_ended: (n, open) => `Ended subagents ${n} · ${open ? 'shown ▾' : 'folded ▸'}`,
    wtb_gaps: open => open ? 'Fold idle time' : 'Show idle time',
    wtb_quiet: 'No news',
    wtb_key_tip: 'Press a to jump to the next session awaiting approval',
    wtb_toast: task => `Awaiting approval: ${task}`,
    instruction_sync_copy: 'Copy request for your agent',

    instruction_sync_copied: 'Copied',
    instruction_sync_prompt: project => `For this project (absolute path ${project}), inspect the instructions and skill sources Codex and Claude Code actually load. Propose sharing common instructions and linking selected skill originals through Agent HUD. Preserve existing files and global settings. Flag instruction overrides, exclusions, and same-name skills with different sources. Show the proposed changes and wait for my approval before editing. After applying, verify the instructions and skills in a new session of each agent.`,
  badge_on_tip: a => `${a} can use this skill in this project`,
  badge_off_tip: a => `Unavailable in ${a}`,
  no_skills: 'No skills found',
  link_failed: 'Could not share that skill: ',
    set_apply: 'Apply', set_applied: 'Applied', set_clear: 'Stop applying',
    assign_confirm: (g, p, pl, sk, instructions) => `Apply "${g}" to this project?\n${p}\n\nALWAYS: ${pl}\n${sk} skill${sk===1?'':'s'} linked in${instructions ? '\nTask instructions applied' : ''}\nEverything else: EXCLUDED (in this project only)\nCheck in a new session.`,
    unassign_confirm: (g, p) => `Stop applying "${g}" here?\n${p}\n\nTask instructions and group-owned skill links are removed. Plugins and ALWAYS / EXCLUDED go back to what they were before. Values you changed yourself afterwards stay. Check in a new session.`,
    kind_plugin: 'plugin', kind_skill: 'skill',
    add_member_ph: '+ add a plugin or skill…',
    member_plugin_tip: 'ALWAYS in this project',
    member_skill_tip: 'Linked into this project',
    assign_failed: 'There was a problem applying that group: ',
    on: 'Always', off: 'Off', manual: 'By name', name_only: 'Name only',
    remove: '×', remove_tip: (m,g) => `take ${m} out of "${g}"`,
    remove_confirm: (m,g) => `Remove ${m} from group "${g}"?`,

    group_still_visible: 'Still available',
    group_more: n => `+${n} more`,

    fixed_codex: 'Codex global',
    fixed_codex_tip: 'This skill comes from Codex settings, so it cannot be turned off per project. To turn it off, run Codex from the Group with "Copy Codex launch command".',
    fixed_codex_label: 'Codex global · turn off in a Group',
    fixed_codex_sub: n => `Codex plugin ${n} · set by Codex global settings`,
    chip_all: 'All', col_name: 'Name', col_tokens: 'Tokens', col_agents: 'Read by', col_state: 'State',
    grp_plugins: n => `Plugins · ${n}`, grp_loose: n => `Standalone skills · ${n}`,
    grp_codex: n => `Codex plugin skills · ${n} — cannot be changed here`,
    grp_tag: g => 'Group ' + g, plugin_seg_on: 'On', plugin_seg_off: 'Off', read_full_short: 'Read all',
    setup_share_sub: 'Link agents to the same skill folders',
    wt_sub: n => `${n} other checkout${n === 1 ? '' : 's'} of this repository`,
    group_codex_copy: 'Copy Codex launch command',
    group_codex_copied: 'Copied',
    new_group: '+ New group', new_group_tip: 'e.g. one for coding, one for video',
    new_group_name_prompt: 'Name for the new group (e.g. "dev", "video"):',
    new_group_first_prompt: 'Enter the first plugin or skill, or leave blank to start with instructions.\n',
    group_edit_instructions: 'Instructions',
    group_instruction_label: name => `Markdown instructions for “${name}” (apply again to use changes)`,
    group_save_instructions: 'Save instructions',
    group_snapshot: 'Save current switches as a group',
    setup_share: 'Skill sharing setup',
    setup_rules: 'Instructions',
    setup_sources: 'Source conflict',
    setup_unlinked: 'Blocked',
    setup_empty: 'No shareable skills',
    setup_name: 'Group name',
    setup_instructions: 'Task instructions (optional)',
    setup_include_global: 'Claude switches + global',
    setup_select_skills: 'Project skills',
    setup_saved: 'Just saved',
    disk_outcome: 'Disk status',
    groups_guide: 'A group is a bundle of plugins and skills switched on together. Applying a group to a project flips all its switches at once. Switches take effect the next time you open the agent.',
    group_pill_stale: 'Group changed · apply again',
    group_applied_here: 'Applied to this project',
    group_worktrees_btn: n => `${n} worktrees ▾`,
    group_compare_short: 'Compare',
    group_empty_note: 'Nothing is switched on. Call the skills you need by name.',
    group_save_now: 'Save current state',
    group_save_hint: 'You can save this project\'s current switches as a new group.',
    disk_members: 'Members',
    disk_instructions_ok: 'Found',
    disk_instructions_missing: 'Missing',
    disk_missing: 'Missing',
    group_cancel_instructions: 'Cancel',
    group_instructions_pending: 'Instruction files differ',
    group_definition_stale: 'Saved changes',
    group_definition_unknown: 'Applied version unrecorded',
    group_compare_sources: 'Compare sources',
    group_share_claude: 'Find Claude skill link',
    group_claude_settings: 'Claude link settings',
    disk_verify_copy: 'Copy check request',
    disk_verify_prompt: (project, group) => `Verify group ${group} in new Codex and Claude Code sessions for ${project}. List the task instructions and skills each agent actually loads, and report any differences from Agent HUD. Use the group Codex launch command if you want to exclude skills outside the group.`,
    group_instructions_conflict: 'Instruction file conflict',
    group_reapply: 'Apply again',
    group_repo_apply: n => `Apply to ${n} repository worktrees`,
    group_repo_clear: n => `Clear in ${n} repository worktrees`,
    group_repo_confirm: (action, name) => `${action}?\n${name}\nCheck in a new session.`,
    group_repo_done: n => `Updated ${n} repository worktrees.`,
    new_group_file_prompt: 'Skills with this name differ in content. Enter the number of the file to use:\n',
    no_groups: 'No groups yet',
  import_unconfirmed: 'not confirmed',
  import_unconfirmed_tip: 'This import points outside the project. Claude Code reads it only after you approve external imports, so it is not in the totals.',
  skill_name_only_tip: 'The AI sees only the name, not the description (skillOverrides: name-only). Click to change.',
  hl_truncated: '(cut at the size limit)',
  related_doc: 'related document',
  related_doc_tip: 'Mentioned by path in this file. Read only when needed, so it is not in the startup totals. Found automatically from the text, so it may be wrong.',
  old_service_warning: 'Settings for an older install.sh service (com.agent-hud) are still here. If it runs alongside this Homebrew install, both use the same data folder. This command stops and removes it.',
  claude_excluded: 'excluded from Claude Code',
  claude_excluded_tip: 'Claude Code does not read this file in this project (claudeMdExcludes). Other agents are not affected.',
  comp: {agents: 'agents', mcp: 'MCP', commands: 'commands', hooks: 'hooks', lsp: 'LSP',
    monitors: 'monitors', bin: 'binaries', settings: 'settings'},
  comp_count: (label, n) => `${n} ${label}`,
  comp_tip: n => `Also in this plugin: ${n}. Only skills can be shared with other agents`,
  share_to: names => 'let ' + names.join(', ') + ' use it too',
  claude_connect: n => `Claude Code was found. ${n} skills in this project are not in .claude/skills:`,
  claude_connect_group: g => `Claude Code was found. Apply group "${g}" again to set it up for Claude Code as well.`,
  claude_connect_yes: 'Connect to Claude Code', claude_connect_no: 'Keep as is',
  claude_connect_no_tip: 'Keeps .agents/skills only for this project. You can change it with the checkboxes above.',
  link_dirs_label: 'Skill links',
  link_dirs_tip: 'Checked folders get links. Unchecking keeps existing links.',

  share_short: 'Share',
  share_col: 'Also for other agents',
  share_col_tip: 'When on, other agents such as Codex and Cursor also read this skill. HUD makes a link in the .agents/skills of this folder (and .claude/skills if you chose it).',

  share_done: 'Shared',

  partly: a => `${a} can use only some of the skills in this plugin`,
  add_project: '+ add a folder', add_project_tip: 'Any folder. It does not have to be a git repository',
  add_project_prompt: 'Full path of the folder to add:',
  add_project_failed: 'Could not add that folder: ',
  no_project_yet: 'no folders yet',
  sidebar_search_ph: 'Search folders…',
  sidebar_favorites: 'Favorites', sidebar_recent: 'Recent', sidebar_all: 'All',
  sidebar_no_match: 'No folder matches that search',
  pin_tip: 'Pin to favorites', unpin_tip: 'Remove from favorites',
  forget_tip: 'Remove from this list',
  forget_confirm: p => `Remove this folder from the list?\n\n${p}\n\nThe folder and its settings stay as they are. It comes back when you run an agent session there.`,
  install_app: 'Install app',
  install_manual: 'This browser can’t install it automatically.<br><b>Chrome, Edge:</b> the install icon in the address bar.<br><b>Safari (macOS Sonoma+):</b> File → Add to Dock.',
  tok_head: (enc, total, n) => `${n} skills · ≈${total.toLocaleString()} tokens`,
  tok_head_part: (enc, total, m, n) => `${m}/${n} skills counted · ≈${total.toLocaleString()} tokens`,
  tok_head_none: n => `0/${n} skills counted`,

  tok_hint: {
    setup: 'Set up token counting',
    import: 'Token counter incomplete',
    cache: 'Tokenizer vocabulary missing',
    download: 'Tokenizer download failed',
    error: 'Token counting failed'},
  tok_tip: 'Estimated startup tokens for skill names and descriptions.',
  tok_skill: n => `${n.toLocaleString()} tok`,
  tok_skill_na: 'tok n/a', tok_skill_na_tip: 'This skill\'s name or description is missing or could not be read, so it is not counted.',
  spec_issue: 'format',
  issue: {
    unreadable: () => 'SKILL.md could not be read',
    no_frontmatter: () => 'No YAML frontmatter',
    frontmatter_unclosed: () => 'YAML frontmatter is not closed with ---',
    name_missing: () => 'name is missing',
    name_format: i => `name "${i.name}" — lowercase letters, digits and single hyphens only, max 64`,
    name_mismatch: i => `name "${i.name}" does not match its folder "${i.folder}"`,
    desc_missing: () => 'description is missing',
    desc_long: i => `description is ${i.len} characters (limit 1024)`,
  },
  scan_truncated: 'Partial file scan',
  scope_global: 'Global', scope_project: 'Project',
  ins_sub: 'Files agents read at session start · read-only', ins_order_label: 'Reading order',
  ins_order: 'Global files → project files → documents pulled in with @. An indented line is pulled in by the file above. Edit the file itself to change it. Click a row to see it below.',
  ins_read: 'Read', ins_ref: 'Referenced', ins_none: 'Missing', ins_on_call: 'only when called',
  ins_col_file: 'File', ins_col_size: 'Size', ins_col_mod: 'Modified',
  ins_open: 'Show contents', ins_expand: 'Show or hide related documents',
  ins_rel_more: n => `and ${n} more related document${n === 1 ? '' : 's'}`, ins_rel_all: n => `${n} related documents`,
  ins_howto_btn: 'How to create it',
  ins_howto: (name, tool) => `${name} does not exist. Once it is created, ${tool || 'the agent'} reads it from the next session. Ask your agent to create it; "Copy request for your agent" at the top copies a starting request.`,
  agents_head: 'Subagents',
    no_subagents: 'No subagents',
    loading: 'loading…', error: 'error: ',
    toggle_failed: 'Could not switch that plugin: ', group_update_failed: 'Could not change the group: ',
    plugin_on_tip: 'The AI reads every skill in this plugin at the start of each session in this project. Click to exclude the plugin (from the next session)',
    plugin_off_tip: 'The AI cannot use this plugin in this project. Click to turn it back on (from the next session)',
    skill_on_tip: 'The AI reads this skill\'s name and description at the start of every session in this project. Click so it loads only when you type /name (from the next session)',
    skill_off_tip: 'The AI cannot use this skill in this project. Click to turn it back on (from the next session)',
    skill_manual_tip: 'The AI does not know this skill exists until you type /name in the chat. Click to exclude it (from the next session)',
    skill_manual_md_tip: 'This skill\'s own SKILL.md says disable-model-invocation: true, so it works this way in every project. Click to exclude it from this project (from the next session). To let the AI use it on its own, change that file',
    skill_toggle_failed: 'Could not switch that skill: ',
    skills_count: n => n + (n === 1 ? ' skill' : ' skills'),
    from: 'from: ',
    read_full_tip: 'Read the full description',
    no_skills_found: 'No skills',
    updated: 'updated ', every_n: n => `every ${n}s`, paused: 'paused',
    usage: (mb, cpu) => `${mb}MB` + (cpu === null ? '' : ` · ${cpu}% CPU`),
    period_tip: 'How often this page re-reads the files',
    switching: 'switching…',
    update_available: (v, latest, repo) => `↑ A new version is out: v${latest} (you're on v${v}) · <a href="https://github.com/${repo}/releases/latest" target="_blank" rel="noopener">what's new</a>`,
    update_now: 'Update now', update_running: 'Updating…',
    update_failed: e => `Could not update: ${e}. You can also ask your AI agent: copy the sentence below.`,
    update_copy: 'Copy a request for your AI agent', update_copied: 'Copied',
    update_prompt: (latest, repo) => `Update agent-hud to v${latest}. Follow the "Updating" steps in https://github.com/${repo}#updating`,
    feedback_open: 'send feedback ↗',
  },
  ko: {
  wt_title: '워크트리에 공유',

  wt_root_only: '적용하려면 체크아웃 루트를 선택하세요.',
  wt_query_failed: '워크트리 목록을 읽지 못했습니다.',
  wt_skills: '공유할 스킬', wt_targets: '저장된 워크트리 구성',
  wt_preview: '미리보기', wt_apply: '없는 스킬 추가',
  wt_auto_on: '새 워크트리에 자동 적용', wt_auto_off: '자동 적용 끄기',



  wt_confirm: '미리보기에 나온 경로에 없는 스킬만 추가할까요? 기존 파일·링크와 충돌 항목은 유지하고, 쓰기 전에 대상 상태를 다시 확인합니다.',
  wt_claude_impact: '.claude/skills 폴더를 만들면 Claude Code가 워크트리에서 읽는 스킬이 달라질 수 있습니다.',
  wt_auto_confirm: '선택한 구성을 저장소의 새 worktree에 자동 적용할까요? 이미 있는 worktree는 바꾸지 않으며 스킬을 삭제하지 않습니다.',
  wt_override_confirm: '이 worktree의 자동 적용 방식을 저장할까요? 별도 구성은 위에서 선택한 스킬과 디렉터리를 사용합니다. 기존 스킬은 유지됩니다.',
  wt_inherit: '저장소 기본 구성', wt_exclude: '자동 적용 제외', wt_custom: '위 선택으로 별도 구성',
  wt_saved: '저장했습니다', wt_unavailable: '사용 불가 또는 미확인', wt_detached: 'detached HEAD',
  wt_preview_needed: '미리보기 필요',
  wt_created: '추가됨', wt_linked: '연결됨', wt_original: '원본 폴더',
  wt_missing: '없음', wt_broken: '끊어진 링크', wt_conflict: '다른 원본',
  wt_occupied: '기존 파일·폴더', wt_blocked: '링크 또는 접근 불가 디렉터리',
  wt_source_missing: '원본 사용 불가', wt_choose: '스킬·디렉터리·worktree를 하나 이상 선택하세요.',
  wt_applied_at: at => `마지막 자동 적용: ${new Date(at*1000).toLocaleString()}`,

  wt_detail: '상세', wt_skill_col: '스킬', wt_source_detail: '원본 경로',

    headline_title: '세션 시작 시 읽는 양', crumb_project: '프로젝트', crumb_group: '적용 그룹', sb_sum_more: '자세히',
    headline_none: '시작 지침·스킬 없음',
    hl_instr: n => `지침 ${n}개`, hl_skills: n => `스킬 ${n}개`,
    hl_tok: n => `약 ${n.toLocaleString()}토큰`, hl_tok_na: '토큰 미측정',
    title_activity: '개요', overview_no_group: '적용 없음',
    ov_agents: '지금 이 폴더의 에이전트', ov_todo: '이 폴더에서 정리할 것', ov_count: n => `${n}건`,
    ov_apply: (n, g) => `워크트리 ${n}곳에 「${g}」 적용`, ov_branch: '브랜치', ov_more: n => `외 ${n}개`,
    ov_t_group: '적용 그룹', ov_t_load: '세션 시작 때 읽는 양', ov_t_skills: '항상 켜진 스킬', ov_t_ins: '지침 파일',
    ov_grp_sub: (p, s) => `플러그인 ${p} · 스킬 ${s}`, ov_grp_link: '그룹 보기',
    ov_load_sub: cx => 'Claude Code 기준' + (cx === null ? '' : ` · Codex 약 ${cx.toLocaleString()}`),
    ov_skills_sub: (m, o) => `이름 칠 때만 ${m} · 제외 ${o}`, ov_skills_link: '스킬 보기',
    ov_ins_related: n => ` + 관련 ${n}`, ov_ins_sub: n => `없음 ${n}`, ov_ins_link: '지침 보기',
    ov_st_work: '작업 중', ov_st_idle: '대기', ov_st_off: '연결 안 됨', ov_expand: '펼치기', ov_collapse: '접기',
    ov_todo_ins: n => `지침 파일 ${n}개가 없습니다.`, ov_todo_ins_ok: '지침 파일이 모두 있습니다', ov_howto: '만드는 방법',
    ov_todo_codex: n => `Codex 플러그인 스킬 ${n}개는 여기서 끌 수 없습니다.`, ov_todo_codex_ok: 'Codex 플러그인 스킬 없음',
    ov_todo_link_ok: names => `${names} 연결 정상`, ov_todo_link_off: names => `${names} 연결 안 됨`, ov_link_go: '연결 설정',
    overview_group_partial: '일부 적용', overview_group_applied: '적용됨', activity_unavailable: '현황을 불러올 수 없음',
    activity_project: '프로젝트 선택', activity_unconnected: '미연결', activity_connect: '연결',
    activity_connection: '연결 명령', activity_settings: '연결 설정', activity_guide: '연결 안내',
    activity_empty: '관측 대기 중', activity_children: n => '하위 에이전트 ' + n,
    activity_recent: '최근 관측', activity_tool_kinds: {shell:'셸', read:'읽기', edit:'편집', search:'검색', skill:'스킬', agent:'에이전트'},
    activity_tools: n => '도구 호출 ' + n,
    activity_states: {unknown:'상태 미확인', session_started:'세션 시작', working:'작업 중', model_started:'모델 호출 중', model_finished:'모델 호출 종료',
      tool_started:'도구 실행 중', tool_requested:'도구 요청', approval_requested:'승인 요청', turn_ended:'턴 종료',
      session_ended:'세션 종료', skill_invoked:'스킬 호출', instruction_loaded:'지침 로드',
      skill_read:'스킬 파일 읽음'},
    title_groups: '그룹', title_instructions: '지침', title_skills: '스킬',
    title_worktrees: '워크트리', wtb_list: '목록', wtb_diagram: '도식',
    wtb_title: '워크트리 · 세션 · 단계', wtb_diagram_title: '시간 흐름으로 보기', wtb_axis: '워크트리 · 세션 · 하위 에이전트',
    wtb_chip_all: '전체', wtb_chip_working: '작업 중', wtb_chip_approval: '승인 대기', wtb_chip_none: '선언 없음',
    wtb_col_wt: '워크트리', wtb_col_session: '세션 · 작업', wtb_col_stage: '단계',
    wtb_no_task: '작업 미선언', wtb_done: '완료', wtb_sub: '하위 에이전트', wtb_now: '지금', wtb_before: '선언 전',
    wtb_st_approval: '승인 대기', wtb_st_ended: '종료', wtb_reads: '단계별로 읽은 것',
    wtb_empty: '최근 24시간 동안 이 프로젝트에서 관측된 세션이 없습니다',
    wtb_ranges: {600: '10분', 3600: '1시간', 10800: '3시간', 21600: '6시간', 86400: '24시간'},
    wtb_min: m => `${m}분`, wtb_hr: h => `${h}시간`,
    wtb_for: d => `${d}째`,
    wtb_invoked: s => `${s} 호출`,
    wtb_read: s => `${s} 읽음`,
    wtb_idle: (n, open) => `세션이 없는 워크트리 ${n}개${open ? ' ▾' : '는 접혀 있음 ▸'}`,
    wtb_ended: (n, m, k, open) => `종료된 세션 ${n}${m ? ` · 소식 없음 ${m}` : ''}${k ? ` · 안 봄 ${k}` : ''} · ${open ? '펼침 ▾' : '접힘 ▸'}`,
    wtb_st_unknown: d => `소식 없음 · ${d}`,
    wtb_unknown_tip: '15분 넘게 소식 없음 — 끝났거나 오래 걸리는 작업 중',
    wtb_unseen: '안 봄', wtb_unseen_tip: '새로 끝남 · 아직 안 봄',
    wtb_sub_ended: (n, open) => `끝난 하위 에이전트 ${n}개 · ${open ? '펼침 ▾' : '접힘 ▸'}`,
    wtb_gaps: open => open ? '쉬는 시간 접기' : '쉬는 시간 펴기',
    wtb_quiet: '소식 없음',
    wtb_key_tip: 'a 키로 다음 승인 대기 세션으로 이동',
    wtb_toast: task => `승인 대기: ${task}`,
    instruction_sync_copy: '에이전트에게 보낼 요청 복사',

    instruction_sync_copied: '복사됨',
    instruction_sync_prompt: project => `프로젝트 절대 경로 ${project}에서 Codex와 Claude Code가 실제로 읽는 지침과 스킬 원본을 확인해줘. 공통 지침을 공유하고 Agent HUD로 선택한 스킬 원본을 연결하는 방법을 제안해줘. 기존 파일과 전역 설정을 보존하고 지침 우선순위, 제외 설정, 이름은 같지만 원본이 다른 스킬을 알려줘. 변경안을 먼저 보여주고 내가 확인한 뒤에만 파일을 바꿔줘. 적용 후 두 에이전트의 새 세션에서 실제로 읽는 지침과 스킬을 확인해줘.`,
  badge_on_tip: a => `${a}가 이 프로젝트에서 이 스킬을 쓸 수 있습니다`,
  badge_off_tip: a => `${a}에서 사용 불가`,
  no_skills: '스킬 없음',
  link_failed: '스킬을 넣지 못했습니다: ',
    set_apply: '적용', set_applied: '적용 중', set_clear: '적용 해제',
    assign_confirm: (g, p, pl, sk, instructions) => `"${g}"를 이 프로젝트에 적용할까요?\n${p}\n\n항상: ${pl}\n스킬 ${sk}개 연결${instructions ? '\n작업 지침 적용' : ''}\n그 밖의 플러그인과 스킬: 제외 (이 프로젝트에서만)\n새 세션에서 확인하세요.`,
    unassign_confirm: (g, p) => `"${g}" 적용을 풀까요?\n${p}\n\n작업 지침과 스킬 링크를 정리합니다. 플러그인과 항상·제외 상태를 적용 전으로 되돌립니다. 적용 뒤 직접 바꾼 값은 그대로입니다. 새 세션에서 확인하세요.`,
    kind_plugin: '플러그인', kind_skill: '스킬',
    add_member_ph: '+ 플러그인 또는 스킬 추가…',
    member_plugin_tip: '이 프로젝트에서 항상',
    member_skill_tip: '이 프로젝트에 걸려 있음',
    assign_failed: '그룹을 적용하는 중 문제가 생겼습니다: ',
    on: '항상', off: '제외', manual: '이름 칠 때만', name_only: '이름만 노출',
    remove: '×', remove_tip: (m,g) => `"${g}" 그룹에서 ${m} 빼기`,
    remove_confirm: (m,g) => `"${g}" 그룹에서 ${m} 뺄까요?`,

    group_still_visible: '계속 읽는 스킬',
    group_more: n => `외 ${n}개`,

    fixed_codex: 'Codex 전역',
    fixed_codex_tip: 'Codex 설정에 들어 있는 스킬이라 프로젝트별로 끌 수 없습니다. 끄려면 그룹의 「Codex 실행 명령 복사」로 실행하세요.',
    fixed_codex_label: 'Codex 전역 · 그룹에서 끄기',
    fixed_codex_sub: n => `Codex 플러그인 ${n} · Codex 전역 설정이 정함`,
    chip_all: '전체', col_name: '이름', col_tokens: '토큰', col_agents: '읽는 에이전트', col_state: '상태',
    grp_plugins: n => `플러그인 · ${n}`, grp_loose: n => `개별 스킬 · ${n}`,
    grp_codex: n => `Codex 플러그인 스킬 · ${n} — 여기서 바꿀 수 없음`,
    grp_tag: g => '그룹 ' + g, plugin_seg_on: '켬', plugin_seg_off: '끔', read_full_short: '전체 보기',
    setup_share_sub: '에이전트끼리 같은 스킬 폴더를 보게 연결',
    wt_sub: n => `이 저장소의 다른 체크아웃 ${n}곳`,
    group_codex_copy: 'Codex 실행 명령 복사',
    group_codex_copied: '복사됨',
    new_group: '+ 새 그룹', new_group_tip: '예: 개발용, 영상제작용',
    new_group_name_prompt: '새 그룹 이름 (예: "개발", "영상제작"):',
    new_group_first_prompt: '첫 플러그인이나 스킬을 입력하세요. 지침부터 넣으려면 비워 두세요.\n',
    group_edit_instructions: '지침 편집',
    group_instruction_label: name => `“${name}”의 마크다운 지침 (변경하려면 다시 적용)`,
    group_save_instructions: '지침 저장',
    group_snapshot: '지금 스위치를 그룹으로 저장',
    setup_share: '스킬 공유 설정',
    setup_rules: '지침',
    setup_sources: '원본 충돌',
    setup_unlinked: '연결 불가',
    setup_empty: '공유할 스킬 없음',
    setup_name: '그룹 이름',
    setup_instructions: '작업 지침 (선택)',
    setup_include_global: 'Claude 스위치·전역 포함',
    setup_select_skills: '프로젝트 스킬',
    setup_saved: '방금 저장됨',
    disk_outcome: '디스크 상태',
    groups_guide: '그룹은 함께 켜는 플러그인과 스킬의 묶음입니다. 프로젝트에 그룹을 적용하면 그 안의 스위치가 한꺼번에 바뀝니다. 스위치는 에이전트를 다음에 새로 열 때부터 적용됩니다.',
    group_pill_stale: '그룹 정의가 바뀜 · 다시 적용 필요',
    group_applied_here: '이 프로젝트에 적용 중',
    group_worktrees_btn: n => `워크트리 ${n}곳에 ▾`,
    group_compare_short: '비교',
    group_empty_note: '아무것도 켜지 않습니다. 필요한 스킬은 이름으로 호출합니다.',
    group_save_now: '지금 상태로 저장',
    group_save_hint: '지금 이 프로젝트의 스위치를 그대로 새 그룹으로 저장할 수 있습니다.',
    disk_members: '구성원',
    disk_instructions_ok: '확인',
    disk_instructions_missing: '누락',
    disk_missing: '누락',
    group_cancel_instructions: '취소',
    group_instructions_pending: '지침 파일 상태 다름',
    group_definition_stale: '저장한 변경 있음',
    group_definition_unknown: '적용 버전 미기록',
    group_compare_sources: '원본 비교',
    group_share_claude: 'Claude 스킬 연결 찾기',
    group_claude_settings: 'Claude 연결 설정',
    disk_verify_copy: '확인 요청문 복사',
    disk_verify_prompt: (project, group) => `${project}에서 Codex와 Claude Code의 새 세션을 열고 그룹 ${group}을 확인해줘. 두 에이전트가 실제로 읽은 작업 지침과 스킬을 적고 Agent HUD와 다른 부분을 알려줘. 그룹 밖 Codex 스킬을 제외하려면 그룹의 Codex 실행 명령을 사용해줘.`,
    group_instructions_conflict: '지침 파일 충돌',
    group_reapply: '다시 적용',
    group_repo_apply: n => `이 저장소의 워크트리 ${n}곳에 적용`,
    group_repo_clear: n => `이 저장소의 워크트리 ${n}곳에서 해제`,
    group_repo_confirm: (action, name) => `${action}하시겠어요?\n${name}\n새 세션에서 확인하세요.`,
    group_repo_done: n => `워크트리 ${n}곳에 반영했습니다.`,
    new_group_file_prompt: '이 이름의 스킬은 내용이 서로 다릅니다. 사용할 파일의 번호를 입력하세요:\n',
    no_groups: '그룹이 없습니다',
  import_unconfirmed: '적용 미확인',
  import_unconfirmed_tip: '프로젝트 밖을 가리키는 가져오기입니다. 외부 가져오기를 승인해야 Claude Code가 읽으므로 합계에 넣지 않았습니다.',
  skill_name_only_tip: 'AI에게 이름만 보이고 설명은 안 보입니다 (skillOverrides: name-only). 누르면 바뀝니다.',
  hl_truncated: '(크기 한도에서 잘림)',
  related_doc: '관련 문서',
  related_doc_tip: '이 파일 본문에 경로로 적힌 문서입니다. 필요할 때만 읽히므로 시작 합계에는 없습니다. 글자에서 자동으로 찾은 것이라 틀릴 수 있습니다.',
  old_service_warning: '예전 install.sh 서비스(com.agent-hud) 설정이 남아 있습니다. 이 Homebrew 설치본과 함께 돌면 같은 데이터 폴더를 씁니다. 이 명령으로 끄고 지울 수 있습니다.',
  claude_excluded: 'Claude Code에서 제외',
  claude_excluded_tip: '이 프로젝트에서 Claude Code는 이 파일을 읽지 않습니다 (claudeMdExcludes). 다른 에이전트와는 상관없습니다.',
  comp: {agents: '서브에이전트', mcp: 'MCP', commands: '커맨드', hooks: '훅', lsp: 'LSP',
    monitors: '모니터', bin: '실행파일', settings: '기본설정'},
  comp_count: (label, n) => `${label} ${n}개`,
  comp_tip: n => `이 플러그인에 같이 든 것: ${n}. 다른 에이전트에 보낼 수 있는 것은 스킬뿐입니다`,
  share_to: names => names.join('·') + '도 쓰게 하기',
  claude_connect: n => `Claude Code를 찾았습니다. 이 프로젝트의 스킬 ${n}개가 .claude/skills에 없습니다:`,
  claude_connect_group: g => `Claude Code를 찾았습니다. "${g}" 그룹을 다시 적용하면 Claude Code에도 맞춰집니다.`,
  claude_connect_yes: 'Claude Code에도 연결', claude_connect_no: '그대로 두기',
  claude_connect_no_tip: '이 프로젝트는 .agents/skills만 씁니다. 위의 체크박스로 바꿀 수 있습니다.',
  link_dirs_label: '스킬 연결',
  link_dirs_tip: '선택한 폴더에 링크를 만듭니다. 선택을 풀어도 기존 링크는 남습니다.',

  share_short: '공유',
  share_col: '다른 에이전트도 쓰기',
  share_col_tip: '켜면 이 스킬을 Codex·Cursor 같은 다른 에이전트도 읽습니다. 이 폴더의 .agents/skills(고른 경우 .claude/skills 도)에 링크를 만들어 줍니다.',

  share_done: '공유됨',

  partly: a => `${a}는 이 플러그인의 스킬 중 일부만 쓸 수 있습니다`,
  add_project: '+ 폴더 추가', add_project_tip: '아무 폴더나 됩니다. git 저장소가 아니어도 됩니다',
  add_project_prompt: '추가할 폴더의 전체 경로:',
  add_project_failed: '폴더를 추가하지 못했습니다: ',
  no_project_yet: '아직 폴더가 없습니다',
  sidebar_search_ph: '폴더 검색…',
  sidebar_favorites: '즐겨찾기', sidebar_recent: '최근 사용', sidebar_all: '전체',
  sidebar_no_match: '검색 결과가 없습니다',
  pin_tip: '즐겨찾기에 추가', unpin_tip: '즐겨찾기에서 제거',
  forget_tip: '목록에서 빼기',
  forget_confirm: p => `이 폴더를 목록에서 뺄까요?\n\n${p}\n\n폴더와 그 안의 설정은 그대로 둡니다. 그 폴더에서 에이전트 세션을 열면 다시 나타납니다.`,
  install_app: '앱으로 설치',
  install_manual: '이 브라우저는 자동 설치가 안 됩니다.<br><b>Chrome·Edge:</b> 주소창의 설치 아이콘.<br><b>Safari(macOS 소노마 이상):</b> 파일 → Dock에 추가.',
  tok_head: (enc, total, n) => `스킬 ${n}개 · 약 ${total.toLocaleString()}토큰`,
  tok_head_part: (enc, total, m, n) => `스킬 ${n}개 중 ${m}개 · 약 ${total.toLocaleString()}토큰`,
  tok_head_none: n => `스킬 ${n}개 · 토큰 미측정`,

  tok_hint: {
    setup: '토큰 세기 설정',
    import: '토큰 도구 미설치',
    cache: '토크나이저 어휘 없음',
    download: '토크나이저 다운로드 실패',
    error: '토큰 세기 실패'},
  tok_tip: '스킬 이름과 설명의 시작 토큰 추정치.',
  tok_skill: n => `${n.toLocaleString()}토큰`,
  tok_skill_na: '못 셈', tok_skill_na_tip: '이 스킬은 이름이나 설명이 없거나 파일을 읽지 못해 세지 않았습니다.',
  spec_issue: '형식 문제',
  issue: {
    unreadable: () => 'SKILL.md를 읽지 못했습니다',
    no_frontmatter: () => 'YAML frontmatter가 없습니다',
    frontmatter_unclosed: () => 'YAML frontmatter가 ---로 닫히지 않았습니다',
    name_missing: () => 'name이 없습니다',
    name_format: i => `name "${i.name}" — 소문자·숫자·하이픈 하나씩만, 64자 이내`,
    name_mismatch: i => `name "${i.name}", 폴더 이름 "${i.folder}" — 서로 다릅니다`,
    desc_missing: () => 'description이 없습니다',
    desc_long: i => `description이 ${i.len}자입니다 (상한 1024)`,
  },
  scan_truncated: '파일 일부 탐색됨',
  scope_global: '전역', scope_project: '프로젝트',
  ins_sub: '에이전트가 세션 시작 때 읽는 파일 · 읽기 전용', ins_order_label: '읽는 순서',
  ins_order: '전역 파일 → 프로젝트 파일 → @로 끌어온 문서. 들여쓴 줄은 위 파일이 끌어온 문서입니다. 바꾸려면 파일을 직접 고치세요. 줄을 누르면 내용이 아래에 펼쳐집니다.',
  ins_read: '읽음', ins_ref: '참조', ins_none: '없음', ins_on_call: '호출 때만',
  ins_col_file: '파일', ins_col_size: '크기', ins_col_mod: '수정',
  ins_open: '내용 보기', ins_expand: '관련 문서 펼치기·접기',
  ins_rel_more: n => `외 ${n}개 관련 문서`, ins_rel_all: n => `관련 문서 ${n}개`,
  ins_howto_btn: '만드는 방법',
  ins_howto: (name, tool) => `${name} 파일이 없습니다. 만들면 다음 세션부터 ${tool || '에이전트'}가 읽습니다. 파일은 에이전트에게 요청해 만드세요. 위쪽 「에이전트에게 보낼 요청 복사」가 요청문의 시작점을 복사해 줍니다.`,
  agents_head: '서브에이전트',
    no_subagents: '서브에이전트 없음',
    loading: '불러오는 중…', error: '오류: ',
    toggle_failed: '켜고 끄지 못했습니다: ', group_update_failed: '그룹을 바꾸지 못했습니다: ',
    plugin_on_tip: '이 프로젝트에서는 세션을 시작할 때마다 AI가 이 플러그인의 스킬을 전부 읽습니다. 누르면 제외됩니다 (다음 세션부터)',
    plugin_off_tip: '이 프로젝트에서는 AI가 이 플러그인을 못 씁니다. 누르면 다시 켜집니다 (다음 세션부터)',
    skill_on_tip: '이 프로젝트에서는 세션을 시작할 때마다 AI가 이 스킬의 이름과 설명을 읽습니다. 누르면 /이름 칠 때만 읽게 됩니다 (다음 세션부터)',
    skill_off_tip: '이 프로젝트에서는 AI가 이 스킬을 못 씁니다. 누르면 다시 켜집니다 (다음 세션부터)',
    skill_manual_tip: '채팅에 /이름 을 치기 전까지 AI는 이 스킬이 있는 줄 모릅니다. 누르면 제외됩니다 (다음 세션부터)',
    skill_manual_md_tip: '이 스킬의 SKILL.md에 disable-model-invocation: true가 적혀 있어 모든 프로젝트에서 이렇게 동작합니다. 누르면 이 프로젝트에서 제외됩니다 (다음 세션부터). 자동으로 쓰게 하려면 그 파일을 고칩니다',
    skill_toggle_failed: '스킬을 켜고 끄지 못했습니다: ',
    skills_count: n => '스킬 ' + n + '개',
    from: '출처: ',
    read_full_tip: '설명 전체 보기',
    no_skills_found: '스킬이 없습니다',
    updated: '갱신 ', every_n: n => `${n}초마다`, paused: '멈춤',
    usage: (mb, cpu) => `${mb}MB` + (cpu === null ? '' : ` · CPU ${cpu}%`),
    period_tip: '이 화면이 파일을 얼마나 자주 다시 읽을지',
    switching: '바꾸는 중…',
    update_available: (v, latest, repo) => `↑ 새 버전이 나왔습니다: v${latest} (지금은 v${v}) · <a href="https://github.com/${repo}/releases/latest" target="_blank" rel="noopener">바뀐 점</a>`,
    update_now: '지금 업데이트', update_running: '업데이트 중…',
    update_failed: e => `업데이트하지 못했습니다: ${e}. AI 에이전트에게 맡기려면 아래 문장을 복사해 붙여넣으세요.`,
    update_copy: 'AI에게 보낼 문장 복사', update_copied: '복사됨',
    update_prompt: (latest, repo) => `agent-hud를 최신 버전(v${latest})으로 업데이트해줘. https://github.com/${repo}#updating 의 "Updating" 절차를 따라줘.`,
    feedback_open: '피드백 보내기 ↗',
  },
};
let lang = new URLSearchParams(location.search).get('lang') || localStorage.getItem('agent-hud-lang') || 'en';
function t(){ return T[lang]; }
function renderLangToggle(){
  document.documentElement.lang = lang;
  document.getElementById('langEn').classList.toggle('active', lang === 'en');
  document.getElementById('langKo').classList.toggle('active', lang === 'ko');
  document.getElementById('installBtn').textContent = t().install_app;
  document.getElementById('sbSearchInput').placeholder = t().sidebar_search_ph;
  closeInstallPop();
}
function setLang(l){
  lang = l;
  localStorage.setItem('agent-hud-lang', lang);
  renderLangToggle();
  renderHeadline();
  renderTopBar();
  renderPeriod();
  renderTabs();
  tick();
}
document.getElementById('langEn').onclick = () => setLang('en');
document.getElementById('langKo').onclick = () => setLang('ko');
renderLangToggle();
let lastTokens = null, lastLoad = null;
// 사이드바 아래 카드: 에이전트마다 세션 시작 때 읽히는 토큰, 맨 아래 줄은 첫 에이전트의 지침·스킬 수.
// 읽는 것이 하나도 없는 에이전트는 줄을 빼고, 토큰을 못 셌으면 그 칸만 비운다. 모든 탭에서 보인다.
function renderHeadline(){
  const el = document.getElementById('sbSummary');
  const ld = lastLoad;
  el.hidden = !ld;
  if(!ld){ el.textContent = ''; return; }
  const rows = Object.entries(ld).filter(([, v]) => v.instructions + v.skills > 0);
  const title = `<div class="r t"><span><i></i>${t().headline_title}</span></div>`;
  if(!rows.length){ el.innerHTML = title + `<div class="f">${t().headline_none}</div>`; return; }
  const first = rows[0][1];
  el.innerHTML = title + rows.map(([a, v]) =>
    `<div class="r"><span>${shortAgent(a)}${v.truncated ? ' <span class="f">' + t().hl_truncated + '</span>' : ''}</span><b class="${v.tokens === null ? 'dim' : ''}">${v.tokens === null ? t().hl_tok_na : t().hl_tok(v.tokens)}</b></div>`).join('')
    + `<div class="r f"><span>${t().hl_instr(first.instructions)} · ${t().hl_skills(first.skills)}</span><a id="sbSumMore">${t().sb_sum_more}</a></div>`;
  document.getElementById('sbSumMore').onclick = () => { selectTab('Instructions & agents (read-only)'); rerender(); };
}
// 본문 위 막대: 현재 프로젝트와 적용 그룹, 지침 동기화 요청 복사. 복사 단추는 입력이 바뀔 때만 다시 만든다(복사됨 표시 유지).
let lastInstructions = null, topCopyKey = null;
function renderTopBar(){
  const p = lastPanels;
  const crumb = document.getElementById('crumb');
  const cur = p && p.project_dir;
  const group = (cur && p.project_groups && p.project_groups[cur]) || '—';
  crumb.innerHTML = t().crumb_project + (cur ? ` / <b></b> · ${t().crumb_group} <b></b>` : '');
  if(cur){ const [n, g] = crumb.querySelectorAll('b'); n.textContent = baseName(cur); g.textContent = group; }
  crumb.title = crumb.textContent;
  const key = [lang, selectedProject, lastInstructions && lastInstructions.project_dir, lastInstructions && lastInstructions.sync_project].join('|');
  if(key === topCopyKey) return;
  topCopyKey = key;
  const slot = document.getElementById('topCopy');
  slot.replaceChildren();
  if(lastInstructions) renderInstructionSync(slot, lastInstructions);
}

let theme = localStorage.getItem('agent-hud-theme') || 'dark';
function renderTheme(){
  document.documentElement.setAttribute('data-theme', theme);
  document.getElementById('themeLight').classList.toggle('active', theme === 'light');
  document.getElementById('themeDark').classList.toggle('active', theme === 'dark');
}
function setTheme(th){
  theme = th;
  localStorage.setItem('agent-hud-theme', theme);
  renderTheme();
}
document.getElementById('themeLight').onclick = () => setTheme('light');
document.getElementById('themeDark').onclick = () => setTheme('dark');
renderTheme();
// Chrome/Edge만 이 이벤트를 준다 -- Safari는 "Dock에 추가"를 코드로 띄우는 API 자체가 없다.
// 버튼은 항상 보이고, 자동화가 되면(prompt 저장돼 있으면) 바로 설치 대화상자를 띄우고,
// 안 되면 드롭다운으로 수동 안내를 보여준다.
let deferredInstallPrompt = null;
window.addEventListener('beforeinstallprompt', (e) => { e.preventDefault(); deferredInstallPrompt = e; });
window.addEventListener('appinstalled', () => { deferredInstallPrompt = null; closeInstallPop(); });
function closeInstallPop(){ document.getElementById('installPop').classList.remove('open'); }
document.getElementById('installBtn').onclick = async (e) => {
  e.stopPropagation();
  if(deferredInstallPrompt){
    deferredInstallPrompt.prompt();
    await deferredInstallPrompt.userChoice;
    deferredInstallPrompt = null;
    return;
  }
  const pop = document.getElementById('installPop');
  pop.innerHTML = t().install_manual;
  pop.classList.toggle('open');
};
document.addEventListener('click', (e) => { if(!e.target.closest('#installWrap')) closeInstallPop(); });
const shortAgent = a => a.replace(' CLI','');
// 스킬 한 줄의 토큰 뱃지. 숫자가 없는데 측정이 켜져 있으면 이름·설명을 못 읽은 스킬이다.
function tokTag(s, tk){
  if(!tk || tk.state !== 'ok') return null;
  const tag = document.createElement('span'); tag.className = 'tag'; tag.style.marginLeft = '8px';
  if(typeof s.tokens === 'number'){ tag.textContent = t().tok_skill(s.tokens); }
  else { tag.textContent = t().tok_skill_na; tag.title = t().tok_skill_na_tip; }
  return tag;
}
// 참고용 토큰 수 요약. 못 셌을 때는 0이나 어림값 대신 "측정 안 함"과 setup 명령을 보여준다.
function renderTokens(c, tk, agents){
  if(!tk) return;
  const box = document.createElement('div'); box.className = 'loadline';
  box.title = [t().tok_tip, tk.encoding].filter(Boolean).join(' · ');
  const line = document.createElement('div'); box.appendChild(line);
  if(tk.state === 'ok'){
    // 전부 센 값만 "합계"라 부른다. 일부만 셌으면 센 것의 합이라고 밝히고, 하나도 못 셌으면 숫자를 내지 않는다.
    line.textContent = tk.measured === tk.skills ? t().tok_head(tk.encoding, tk.total, tk.skills)
      : tk.measured === 0 ? t().tok_head_none(tk.skills)
      : t().tok_head_part(tk.encoding, tk.total, tk.measured, tk.skills);
  } else {
    box.className += ' loadline-off';
    line.textContent = t().skills_count(tk.skills) + ' · ' + (t().tok_hint[tk.state] || t().tok_hint.error);
    const cmd = document.createElement('code'); cmd.textContent = tk.setup; cmd.style.userSelect = 'all';
    box.appendChild(cmd);
  }
  c.appendChild(box);
}
const fmtTime = ts => new Date(ts*1000).toLocaleDateString(undefined,{month:'2-digit',day:'2-digit'}) + ' ' + new Date(ts*1000).toLocaleTimeString(undefined,{hour:'2-digit',minute:'2-digit'});
const TITLE_MAP = { Activity: 'title_activity', Groups: 'title_groups', 'Instructions & agents (read-only)': 'title_instructions', 'Skills (who can see them)': 'title_skills', Worktrees: 'title_worktrees' };
const TABS = ['Activity', 'Skills (who can see them)', 'Instructions & agents (read-only)', 'Groups', 'Worktrees'];
// ?tab= 이 있으면 그걸 쓴다. 특정 탭을 링크로 걸거나 캡처할 때 필요하다.
let activeTab = new URLSearchParams(location.search).get('tab') || localStorage.getItem('agent-hud-tab') || TABS[0];
if(activeTab === 'Overview') activeTab = 'Activity';
// 탭 이름이 바뀌면 저장된 값이 어느 패널과도 안 맞아 빈 화면이 된다.
if(!TABS.includes(activeTab)) activeTab = TABS[0];
function selectTab(tab){
  activeTab = tab;
  localStorage.setItem('agent-hud-tab', tab);
  renderTabs();
  // 탭 본문은 서버 응답을 기다리지 않고 마지막 상태로 먼저 그린다. 이 함수를 거치는 모든 호출이 같다.
  if(lastState && lastStateUrl === stateUrl()) paintBody(lastState);
}
function renderTabs(){
  const bar = document.getElementById('tabs');
  bar.innerHTML = '';
  for(const tabKey of TABS){
    const el = document.createElement('span');
    el.className = 'tab-opt' + (activeTab === tabKey ? ' active' : '');
    el.textContent = t()[TITLE_MAP[tabKey]];
    el.onclick = () => { selectTab(tabKey); renderHeadline(); rerender(); };
    bar.appendChild(el);
  }
  // 워크트리 탭에서만 탭 옆에 [목록 | 도식]을 둔다. 고른 보기는 기기별로 기억한다.
  const slot = document.getElementById('viewSeg');
  slot.replaceChildren();
  if(activeTab === 'Worktrees') slot.appendChild(segControl(['list', 'diagram'].map(key => ({key, label: t()['wtb_' + key], cls: 'm'})), wtbView, key => {
    wtbView = key;
    try{ localStorage.setItem('agent-hud-wt-view', key); } catch(e){}
    renderTabs();
    if(lastState) paintBody(lastState);
  }));
}
let wtbView = 'list';
try{ if(localStorage.getItem('agent-hud-wt-view') === 'diagram') wtbView = 'diagram'; } catch(e){}
renderTabs();
let polling = true;
// tick()은 polling=false면 즉시 반환한다(파일 내용을 펼쳐두면 그렇게 된다).
// 사용자가 직접 일으킨 재렌더는 그 가드를 넘어가야 한다 -- 재렌더가 열린 박스를
// 어차피 지우므로 여기서 polling도 같이 되살린다.
function rerender(){ polling = true; return tick(); }
let selectedProject = localStorage.getItem('agent-hud-project') || '';
let currentProjectDir = '';
const contentCache = {};
const worktreeDrafts = {};
const worktreeRowOpen = {};
let worktreeOpen = false;
const setupSharingOpen = new Set();
let savedSetup = null;
let setupTarget = null;
// 사이드바 상태: 지금 프로젝트 선택(agent-hud-project)과 같은 자리(localStorage)에 둔다.
// 서버 쪽 파일을 늘리지 않아도 되고, 기기별로 다른 즐겨찾기를 갖는 게 오히려 자연스럽다.
function readJSON(key, fallback){ try{ return JSON.parse(localStorage.getItem(key)) ?? fallback; } catch(e){ return fallback; } }
let favorites = readJSON('agent-hud-favorites', []);
let recents = readJSON('agent-hud-recents', {});
function saveFavorites(){ localStorage.setItem('agent-hud-favorites', JSON.stringify(favorites)); }
function toggleFavorite(path){
  favorites = favorites.includes(path) ? favorites.filter(p => p !== path) : [...favorites, path];
  saveFavorites(); renderSidebar(lastPanels);
}
async function postJSON(path, body){
  const response = await fetch(path, {method: 'POST', body: JSON.stringify(body)});
  return response.json();
}
async function forgetProject(path){
  if(!confirm(t().forget_confirm(path))) return;
  try{ await postJSON('/api/unregister', {path}); }
  catch(e){ alert(t().error + e); return; }
  favorites = favorites.filter(p => p !== path); saveFavorites();
  delete recents[path]; localStorage.setItem('agent-hud-recents', JSON.stringify(recents));
  if(selectedProject === path){
    selectedProject = ''; localStorage.removeItem('agent-hud-project');
    clearPreviousOverview();
  }
  await tick();
}
function clearPreviousOverview(){
  lastStateResponse = ++stateRequest;
  wtbDropToasts();
  if(activeTab === 'Activity'){
    const app = document.getElementById('app');
    app.replaceChildren();
    delete app.dataset.project;
    currentProjectDir = '';
  }
}
function chooseProject(path){
  if(selectedProject !== path) clearPreviousOverview();
  selectedProject = path; localStorage.setItem('agent-hud-project', path);
  recents[path] = Date.now();
  // 화면엔 최근 5개만 보이므로(renderSidebarList) 저장도 5개로 자른다 -- 안 그러면
  // 연 적 있는 프로젝트 전부가 지워지지 않고 계속 쌓인다.
  recents = Object.fromEntries(Object.entries(recents).sort((a, b) => b[1] - a[1]).slice(0, 5));
  localStorage.setItem('agent-hud-recents', JSON.stringify(recents));
  rerender();
}
function baseName(p){ return (p||'').split('/').filter(Boolean).pop() || p; }
function parentName(p){ const parts = (p||'').split('/').filter(Boolean); return parts.length > 1 ? parts[parts.length - 2] : ''; }
let sidebarQuery = '';
let lastPanels = null;
// 프로젝트 선택기. 사이드바 하나가 모든 탭을 대표한다 -- 예전엔 탭마다 드롭다운을 복제해 갖고 있었다.
// 검색창(input)은 HTML에 한 번만 있고 다시 만들지 않는다. 한글 입력 중에 그 노드가 사라지면 조합이 깨진다.
// 목록(.sb-list)만 다시 그린다.
document.getElementById('sbSearchInput').oninput = e => { sidebarQuery = e.target.value; renderSidebarList(); };
function renderSidebar(p){
  lastPanels = p;
  renderSidebarList();
}
function renderSidebarList(){
  const p = lastPanels;
  const listWrap = document.getElementById('sidebar').querySelector('.sb-list');
  listWrap.innerHTML = '';
  const list = (p && p.known_projects) || [];
  const q = sidebarQuery.trim().toLowerCase();
  const matches = pr => !q || pr.toLowerCase().includes(q);
  // 이름이 같은 폴더가 둘 이상이면(예: 여러 워크스페이스의 build/) 상위 폴더명을 옆에 붙인다.
  const nameCounts = {};
  for(const pr of list) nameCounts[baseName(pr)] = (nameCounts[baseName(pr)] || 0) + 1;

  function group(labelKey, paths){
    const shown = paths.filter(matches);
    if(!shown.length) return;
    const g = document.createElement('div'); g.className = 'sb-group';
    const label = document.createElement('div'); label.className = 'sb-label'; label.textContent = t()[labelKey];
    if(labelKey === 'sidebar_all'){
      const n = document.createElement('span'); n.className = 'sb-count'; n.textContent = ' ' + list.length;
      label.appendChild(n);
    }
    g.appendChild(label);
    for(const path of shown){
      const it = document.createElement('div');
      it.className = 'sb-item' + (path === p.project_dir ? ' active' : '') + (favorites.includes(path) ? ' pinned' : '');
      it.title = path;
      const dot = document.createElement('span'); dot.className = 'sb-dot' + (path === p.project_dir ? '' : ' idle');
      const name = document.createElement('span'); name.className = 'sb-name'; name.textContent = baseName(path);
      it.appendChild(dot); it.appendChild(name);
      if(nameCounts[baseName(path)] > 1){
        const parent = document.createElement('span'); parent.className = 'sb-parent'; parent.textContent = parentName(path);
        it.appendChild(parent);
      }
      const groupName = p.project_groups && p.project_groups[path];
      if(groupName){
        const grp = document.createElement('span'); grp.className = 'sb-grp'; grp.textContent = groupName;
        it.appendChild(grp);
      }
      const pin = document.createElement('button'); pin.className = 'sb-pin';
      pin.title = favorites.includes(path) ? t().unpin_tip : t().pin_tip;
      pin.innerHTML = favorites.includes(path)
        ? '<svg width="13" height="13" viewBox="0 0 24 24" fill="currentColor"><path d="M12 2l2.6 6.6L21 9.3l-5 4.6L17.3 21 12 17.6 6.7 21 8 13.9l-5-4.6 6.4-.7L12 2z"/></svg>'
        : '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 2l2.6 6.6L21 9.3l-5 4.6L17.3 21 12 17.6 6.7 21 8 13.9l-5-4.6 6.4-.7L12 2z"/></svg>';
      pin.onclick = (e) => { e.stopPropagation(); toggleFavorite(path); };
      it.appendChild(pin);
      const rm = document.createElement('button'); rm.className = 'sb-pin sb-rm';
      rm.title = t().forget_tip; rm.textContent = '×';
      rm.onclick = (e) => { e.stopPropagation(); forgetProject(path); };
      it.appendChild(rm);
      it.onclick = () => chooseProject(path);
      g.appendChild(it);
    }
    listWrap.appendChild(g);
  }

  const pinned = list.filter(pr => favorites.includes(pr));
  const recent = list.filter(pr => !favorites.includes(pr) && recents[pr])
    .sort((a, b) => (recents[b]||0) - (recents[a]||0)).slice(0, 5);
  const rest = list.filter(pr => !favorites.includes(pr) && !recent.includes(pr));

  group('sidebar_favorites', pinned);
  group('sidebar_recent', recent);
  group('sidebar_all', rest);

  if(!list.length){
    const empty = document.createElement('div'); empty.className = 'sb-empty'; empty.textContent = t().no_project_yet;
    listWrap.appendChild(empty);
  } else if(q && !pinned.some(matches) && !recent.some(matches) && !rest.some(matches)){
    const empty = document.createElement('div'); empty.className = 'sb-empty'; empty.textContent = t().sidebar_no_match;
    listWrap.appendChild(empty);
  }

  const add = document.createElement('div'); add.className = 'sb-add'; add.textContent = t().add_project;
  add.title = t().add_project_tip;
  add.onclick = async () => {
    polling = false;
    let path = '';
    try{
      const p = await postJSON('/api/pick-folder');
      path = p.ok ? p.path : (prompt(t().add_project_prompt) || '').trim();
    } catch(e){ path = (prompt(t().add_project_prompt) || '').trim(); }
    if(!path){ polling = true; return; }
    try{
      const d = await postJSON('/api/register', {path});
      if(!d.ok){ alert(t().add_project_failed + (d.error || t().error)); }
      else chooseProject(path);
    } catch(e){ alert(t().add_project_failed + e); }
    polling = true;
    await tick();
  };
  listWrap.appendChild(add);
}
// ?open=<플러그인> 으로 펼친 채 열 수 있다 (?tab= 과 같은 이유)
const helpOpen = {};
const skillsOpen = Object.fromEntries((new URLSearchParams(location.search).get('open')||'')
  .split(',').filter(Boolean).map(k => [k, true]));
function stateUrl(){
  return '/api/state' + (selectedProject ? ('?project=' + encodeURIComponent(selectedProject)) : '');
}
async function showContent(path, box, caretEl){
  const open = box.classList.contains('open');
  if(open){ box.classList.remove('open'); polling = true; if(caretEl) caretEl.textContent = '▸ '; return; }
  polling = false;
  if(caretEl) caretEl.textContent = '▾ ';
  if(!contentCache[path]){
    box.classList.add('open'); box.textContent = t().loading;
    const r = await fetch('/api/content?path=' + encodeURIComponent(path));
    const d = await r.json();
    contentCache[path] = d.ok ? d.text : (t().error + d.error);
  }
  box.textContent = contentCache[path];
  box.classList.add('open');
}
async function toggle(name, enable, dotEl){
  polling = false; dotEl.classList.add('busy');
  try{
    const d = await postJSON('/api/toggle', {name, enable, project: currentProjectDir});
    if(!d.ok) alert(t().toggle_failed + (d.error || t().error));
  } catch(e){ alert(t().toggle_failed + e); }
  polling = true;
  await tick();
}
// off가 먼저다. 머리말이 수동 전용이어도 off면 목록과 / 메뉴 어디에도 나오지 않는다(공식 문서).
function fixedSkillHelp(row, skill){
  if(skill.fixed !== 'codex-global') return null;
  const button = document.createElement('button');
  button.className = 'skt-fixed';
  button.textContent = t().fixed_codex_label;
  button.title = t().fixed_codex_tip;
  const box = document.createElement('div'); box.className = 'note help-box';
  box.appendChild(document.createTextNode(t().fixed_codex_tip + ' '));
  const link = document.createElement('a'); link.href = '?tab=Groups'; link.textContent = t().title_groups;
  link.onclick = event => {
    event.preventDefault();
    selectTab('Groups');
    rerender();
  };
  box.appendChild(link);
  const key = 'fixed:' + skill.id;
  const display = () => {
    box.style.display = helpOpen[key] ? '' : 'none';
    button.ariaExpanded = String(!!helpOpen[key]);
  };
  button.onclick = event => { event.stopPropagation(); helpOpen[key] = !helpOpen[key]; display(); };
  display();
  row.appendChild(button);
  return box;
}
function skillSwitch(s){
  const st = s.override === 'off' ? 'off' : s.manual_only || s.override === 'user-invocable-only' ? 'manual' : s.override === 'name-only' ? 'name_only' : s.enabled ? 'on' : 'off';
  return { st, next: { on: 'user-invocable-only', name_only: 'user-invocable-only', manual: 'off', off: 'on' }[st] };
}

async function toggleSkill(name, value, el){
  polling = false; el.classList.add('busy');
  try{
    const d = await postJSON('/api/skilltoggle', {name, value, project: currentProjectDir});
    if(!d.ok) alert(t().skill_toggle_failed + (d.error || t().error));
  } catch(e){ alert(t().skill_toggle_failed + e); }
  polling = true;
  await tick();
}
function appendInstructionEditor(container, name, body){
  const row = document.createElement('div'); row.className = 'sub';
  const label = document.createElement('label');
  label.textContent = t().group_instruction_label(name);
  const field = document.createElement('textarea');
  field.value = body || '';
  field.rows = 8;
  field.style.cssText = 'display:block;width:100%;margin:6px 0;background:var(--bg);color:inherit';
  label.appendChild(field);
  const save = document.createElement('button'); save.className = 'btn'; save.textContent = t().group_save_instructions;
  const cancel = document.createElement('button'); cancel.className = 'btn'; cancel.textContent = t().group_cancel_instructions;
  cancel.onclick = () => row.remove();
  save.onclick = async () => {
    save.disabled = true;
    await editGroup('instructions', name, field.value, undefined, undefined, row);
    save.disabled = false;
  };
  row.append(label, save, cancel);
  container.appendChild(row);
  field.focus();
}
async function editGroup(action, group, member, kind, source, editor){
  polling = false;
  try{
    const d = await postJSON('/api/group', {action, group, member, kind: kind || 'plugin', source, project: currentProjectDir});
    if(!d.ok) alert(t().group_update_failed + (d.error || t().error));
    else if(editor) editor.remove();
    else if(action === 'snapshot') selectTab('Groups');
  } catch(e){ alert(t().group_update_failed + e); }
  polling = true;
  await tick();
}
async function connectClaude(keep){
  polling = false;
  try{
    const d = await postJSON('/api/claudeconnect', {keep, project: currentProjectDir});
    if(!d.ok) alert(t().link_failed + (d.error || t().error));
  } catch(e){ alert(t().link_failed + e); }
  polling = true;
  await tick();
}
async function setLinkDirs(dirs){
  polling = false;
  try{
    const d = await postJSON('/api/linkdirs', {dirs, project: currentProjectDir});
    if(!d.ok) alert(t().link_failed + (d.error || t().error));
  } catch(e){ alert(t().link_failed + e); }
  polling = true;
  await tick();
}
async function linkSkill(names, on, el, source){
  polling = false; el.classList.add('busy');
  try{
    const d = await postJSON('/api/linkskill', {names: [].concat(names), on, project: currentProjectDir, source});
    if(!d.ok) alert(t().link_failed + (d.error || t().error));
  } catch(e){ alert(t().link_failed + e); }
  polling = true;
  await tick();
}
async function assignSet(name, btn, scope){
  polling = false; btn.classList.add('busy'); btn.textContent = t().switching;
  const project = currentProjectDir;
  try{
    const d = await postJSON('/api/activate', {group: name, project, scope});
    if(scope === 'repo'){
      const rows = Object.entries(d.results || {});
      const failed = rows.filter(([, result]) => !result.ok);
      if(d.ok) alert(t().group_repo_done(rows.length));
      else alert([d.error, ...failed.map(([path, result]) => `${path} — ${result.error}`)].filter(Boolean).join('\n') || t().error);
    } else if(!d.ok) alert(t().assign_failed + (d.error || t().error));
  } catch(e){ alert(t().assign_failed + e); }
  polling = true;
  await tick();
}
// 피드백은 GitHub Issues로 받는다. 코딩 에이전트를 쓰는 사람이 대상이라 GitHub 계정이
// 걸림돌이 될 가능성이 낮고, 별도 수신 서버를 두는 것보다 이슈 폼 하나가 낫다. 버전은 링크가 미리 채워 보낸다.
function renderFeedback(upd){
  const a = document.getElementById('fbLink');
  a.textContent = t().feedback_open;
  a.href = `https://github.com/${upd.repo}/issues/new?template=feedback.yml&version=${encodeURIComponent(upd.version)}`;
}
// 업데이트 알림. Homebrew 설치본은 버튼 하나로 끝낸다(brew가 파일을 바꾸고 서버가 새 코드로 다시 뜬다).
// git 설치본은 코드를 고쳐 쓰고 있을 수 있어 에이전트에게 맡길 문장을 복사해 준다.
// 배너는 tick마다 다시 그려지므로 버튼 상태는 updState에 둔다.
let updState = '';  // '' | 'running' | 'copied' | 'failed'
let updError = '';
const OLD_SERVICE_STOP = 'launchctl bootout gui/$(id -u)/com.agent-hud; rm -f ~/Library/LaunchAgents/com.agent-hud.plist';
function renderOldService(upd){
  const el = document.getElementById('oldServiceBanner');
  if(!(upd && upd.old_service)){ el.style.display = 'none'; return; }
  el.style.display = '';
  el.textContent = '';
  el.appendChild(document.createTextNode(t().old_service_warning + ' '));
  const code = document.createElement('code'); code.textContent = OLD_SERVICE_STOP; el.appendChild(code);
}

function renderUpdate(upd){
  const el = document.getElementById('updateBanner');
  if(!(upd && upd.has_update)){ el.style.display = 'none'; return; }
  el.innerHTML = t().update_available(upd.version, upd.latest, upd.repo) + ' ';
  const prompt = t().update_prompt(upd.latest, upd.repo);
  const copyBtn = () => {
    const b = document.createElement('button'); b.className = 'btn'; b.textContent = t().update_copy;
    b.onclick = async () => {
      try{ await navigator.clipboard.writeText(prompt); updState = updState === 'failed' ? 'failed' : 'copied'; }
      catch(e){ window.prompt('', prompt); }
      renderUpdate(upd);
    };
    return b;
  };
  if(updState !== 'running'){
    if(upd.brew && updState !== 'failed'){
      const b = document.createElement('button'); b.className = 'btn'; b.textContent = t().update_now;
      b.onclick = () => runUpdate(upd);
      el.append(b);
    } else {
      el.append(copyBtn());
    }
  }
  const msg = updState === 'running' ? t().update_running
    : updState === 'copied' ? t().update_copied
    : updState === 'failed' ? t().update_failed(updError) : '';
  if(msg){ const m = document.createElement('div'); m.style.marginTop = '6px'; m.textContent = msg; el.append(m); }
  if(updState === 'failed'){ const q = document.createElement('code'); q.textContent = prompt; el.append(q); }
  el.style.display = '';
}
async function runUpdate(upd){
  updState = 'running'; renderUpdate(upd);
  try{
    const d = await postJSON('/api/update', {});
    if(d.ok){
      // 서버가 새 코드로 다시 뜨는 동안에는 응답이 없다. 다시 응답하면 새로고침한다.
      await new Promise(r => setTimeout(r, 2000));
      for(let i = 0; i < 60; i++){
        try{ if((await fetch('/manifest.json')).ok) break; } catch(e){}
        await new Promise(r => setTimeout(r, 1000));
      }
      location.reload(); return;
    }
    updState = 'failed'; updError = d.error || 'unknown error';
  } catch(e){ updState = 'failed'; updError = String(e); }
  renderUpdate(upd);
}
function wtState(state){ return t()['wt_' + state] || state; }
const WT_WARN = ['conflict', 'broken', 'occupied', 'blocked', 'source_missing'];
// 폴더별 상태 개수: ".agents/skills: 연결됨 2, 없음 1 · .claude/skills: ..."
function wtSummary(skills){
  const by = {};
  for(const s of skills){ const d = by[s.dir] ||= {}; d[s.state] = (d[s.state] || 0) + 1; }
  return Object.entries(by).map(([dir, c]) =>
    dir + ': ' + Object.entries(c).map(([st, n]) => wtState(st) + ' ' + n).join(', ')).join(' · ');
}
// 스킬 한 행, 대상 폴더별 상태 열. 펼침 여부는 프로젝트+워크트리별로 폴링 재렌더 뒤에도 유지한다.
function wtDetail(row, project){
  const key = project + '\n' + row.path;
  const d = document.createElement('details'); d.className = 'wt-detail';
  d.open = !!worktreeRowOpen[key]; d.ontoggle = () => { worktreeRowOpen[key] = d.open; };
  const s = document.createElement('summary'); s.textContent = t().wt_detail; d.appendChild(s);
  const dirs = [...new Set(row.skills.map(x=>x.dir))];
  const table = document.createElement('table'); table.style.cssText = 'border-collapse:collapse;margin:4px 0';
  const tr = (cells, head) => {
    const r = document.createElement('tr');
    for(const c of cells){
      const td = document.createElement(head ? 'th' : 'td'); td.textContent = c; td.style.cssText = 'padding:2px 10px 2px 0';
      if(head){ td.scope = 'col'; td.style.textAlign = 'left'; }
      r.appendChild(td);
    }
    table.appendChild(r);
  };
  tr([t().wt_skill_col, ...dirs], true);
  for(const name of [...new Set(row.skills.map(x=>x.name))]){
    tr([name, ...dirs.map(dir => { const x = row.skills.find(k=>k.name === name && k.dir === dir); return x ? wtState(x.state) : '-'; })]);
  }
  d.appendChild(table);
  return d;
}
function worktreeRequest(action, project, extra){
  return postJSON('/api/worktrees', {action, project, ...extra});
}
function renderWorktrees(container, w, project){
  if(!w) return;
  const wrap = document.createElement('details'); wrap.className = 'wt-panel';
  wrap.open = worktreeOpen;
  wrap.ontoggle = () => { worktreeOpen = wrap.open; };
  const summary = document.createElement('summary'); summary.textContent = t().wt_title;
  const others = (w.rows || []).filter(r => r.path !== project).length;
  if(others) panelSub(summary, t().wt_sub(others));
  wrap.appendChild(summary);
  const note = (text) => { const n = document.createElement('div'); n.className = 'note'; n.textContent = text; wrap.appendChild(n); return n; };
  if(w.query_failed){ note(t().wt_query_failed); container.appendChild(wrap); return; }
  if(!w.can_apply) note(t().wt_root_only);
  const draft = worktreeDrafts[project] ||= {
    skills: w.config ? w.config.skills.map(s=>({...s})) : w.skills.filter(s=>s.selected).map(s=>({name:s.name,source:s.source})),
    dirs: w.config ? [...w.config.dirs] : ['.agents/skills', '.claude/skills'], targets: [], preview: null, srcOpen: {}
  };
  const config = () => ({skills: draft.skills, dirs: draft.dirs});
  const claudeImpact = () => draft.dirs.includes('.claude/skills') ? '\n\n' + t().wt_claude_impact : '';
  const invalidate = () => { draft.preview = null; output.textContent = t().wt_preview_needed; apply.disabled = true; };
  const skillTitle = document.createElement('div'); skillTitle.textContent = t().wt_skills; skillTitle.style.marginTop = '12px'; wrap.appendChild(skillTitle);
  const skills = document.createElement('div'); skills.style.cssText = 'max-height:170px;overflow:auto;margin:6px 0';
  // Include pinned defaults whose installation is no longer in the source index.
  const choices = [...w.skills];
  for(const selected of draft.skills){
    if(!choices.some(s=>s.name === selected.name && s.source === selected.source)) choices.push(selected);
  }
  // One row per name. Same names from different sources stay a single explicit choice via the select.
  const sourcesByName = new Map();
  for(const sk of choices){
    if(!sourcesByName.has(sk.name)) sourcesByName.set(sk.name, []);
    sourcesByName.get(sk.name).push(sk.source);
  }
  for(const [name, sources] of sourcesByName){
    const item = document.createElement('div'); item.className = 'wt-skill'; item.dataset.name = name; item.style.cssText = 'font-size:12px;padding:2px 0';
    const pinned = draft.skills.find(s=>s.name === name);
    let source = pinned ? pinned.source : sources[0];
    const label = document.createElement('label');
    const cb = document.createElement('input'); cb.type = 'checkbox'; cb.disabled = !w.can_apply; cb.checked = !!pinned;
    cb.onchange = () => {
      draft.skills = draft.skills.filter(s=>s.name !== name);
      if(cb.checked) draft.skills.push({name,source});
      invalidate();
    };
    label.appendChild(cb); label.appendChild(document.createTextNode(' ' + name)); item.appendChild(label);
    if(sources.length > 1){
      const pick = document.createElement('select'); pick.style.cssText = 'margin-left:8px;max-width:60%'; pick.disabled = !w.can_apply;
      for(const s of sources){ const op = document.createElement('option'); op.value = s; op.textContent = s; pick.appendChild(op); }
      pick.value = source;
      pick.onchange = () => {
        source = pick.value;
        if(cb.checked){ draft.skills = draft.skills.map(s=>s.name === name ? {name,source} : s); invalidate(); }
      };
      item.appendChild(pick);
    }
    const more = document.createElement('details'); more.style.cssText = 'margin-left:20px';
    more.open = !!draft.srcOpen[name]; more.ontoggle = () => { draft.srcOpen[name] = more.open; };
    const ms = document.createElement('summary'); ms.textContent = t().wt_source_detail; more.appendChild(ms);
    for(const s of sources){ const p = document.createElement('div'); p.className = 'dim'; p.textContent = s; more.appendChild(p); }
    item.appendChild(more); skills.appendChild(item);
  }
  wrap.appendChild(skills);
  for(const dir of ['.agents/skills','.claude/skills']){
    const label = document.createElement('label'); label.style.marginRight = '12px';
    const cb = document.createElement('input'); cb.type = 'checkbox'; cb.checked = draft.dirs.includes(dir); cb.disabled = !w.can_apply;
    cb.onchange = () => { draft.dirs = draft.dirs.filter(d=>d !== dir); if(cb.checked) draft.dirs.push(dir); invalidate(); };
    label.appendChild(cb); label.appendChild(document.createTextNode(' '+dir)); wrap.appendChild(label);
  }
  const targetTitle = document.createElement('h3'); targetTitle.className = 'section-label'; targetTitle.textContent = t().wt_targets;
  wrap.appendChild(targetTitle);
  for(const row of w.rows){
    const line = document.createElement('div'); line.className = 'wt-row'; line.style.cssText = 'padding:8px 0;border-top:1px solid var(--border);font-size:12px;overflow-wrap:anywhere';
    const label = document.createElement('label'); const cb = document.createElement('input'); cb.type = 'checkbox';
    cb.disabled = !w.can_apply || !row.available; cb.checked = draft.targets.includes(row.path);
    cb.onchange = () => { draft.targets = draft.targets.filter(p=>p !== row.path); if(cb.checked) draft.targets.push(row.path); invalidate(); };
    label.appendChild(cb); label.appendChild(document.createTextNode(' '+row.path+' · '+(row.branch || t().wt_detached)));
    line.appendChild(label);
    const mode = document.createElement('select'); mode.style.marginLeft = '8px'; mode.disabled = !w.can_apply || !row.available;
    for(const value of ['inherit','exclude','custom']){
      const op = document.createElement('option'); op.value=value; op.textContent=t()['wt_'+value]; mode.appendChild(op);
    }
    mode.value = row.mode;
    mode.onchange = async () => {
      const selected = mode.value;
      if(!confirm(t().wt_override_confirm + (selected === 'custom' ? claudeImpact() : ''))){ mode.value = row.mode; return; }
      try{
        const r = await worktreeRequest('override', project, {target:row.path,mode:selected,config:config()});
        if(!r.ok) alert(r.error || t().error);
        await rerender();
      } catch(e){ alert(t().error+e); mode.value=row.mode; }
    };
    line.appendChild(mode);
    const state = document.createElement('div'); state.className = 'dim';
    state.textContent = row.available ? '' : t().wt_unavailable;
    if(row.skills.length) state.textContent += (state.textContent ? ' · ' : '') + wtSummary(row.skills);
    if(row.result){ state.textContent += ' · '+t().wt_applied_at(row.result.at); if(row.result.error) state.textContent += ' · '+row.result.error; }
    line.appendChild(state);
    // Children are appended after the text is final: a later textContent write would wipe them.
    const warns = row.skills.filter(s=>WT_WARN.includes(s.state));
    if(warns.length){
      const warn = document.createElement('div'); warn.className = 'wt-warn'; warn.style.color = 'var(--danger, #e5534b)';
      warn.textContent = warns.map(s=>s.name+' ('+s.dir+'): '+wtState(s.state)).join(', ');
      line.appendChild(warn);
    }
    if(row.skills.length) line.appendChild(wtDetail(row, project));
    wrap.appendChild(line);
  }
  const actions = document.createElement('div'); actions.style.cssText = 'display:flex;gap:8px;flex-wrap:wrap;margin:8px 0'; wrap.appendChild(actions);
  const button = text => { const b = document.createElement('button'); b.textContent=text; b.className='card-action'; actions.appendChild(b); return b; };
  const preview = button(t().wt_preview); preview.disabled = !w.can_apply;
  const apply = button(t().wt_apply); apply.disabled = !w.can_apply || !draft.preview;
  const save = button(t().wt_auto_on); save.disabled = !w.can_apply;
  if(w.enabled) save.className += ' btn-on';
  const off = button(t().wt_auto_off); off.disabled = !w.can_apply || !w.enabled;
  const output = document.createElement('pre'); output.style.cssText = 'white-space:pre-wrap;font:12px/1.5 inherit;overflow-wrap:anywhere'; wrap.appendChild(output);
  function showResult(result){
    const lines = (result.rows||[]).map(r=>r.project+'/'+r.dir+'/'+r.name+' → '+r.source+' · '+wtState(r.state));
    if(result.error) lines.unshift(result.error);
    output.textContent = lines.join('\n') || t().wt_saved;
  }
  if(draft.preview) showResult(draft.preview); else output.textContent = t().wt_preview_needed;
  preview.onclick = async () => {
    try{
      if(!draft.skills.length || !draft.dirs.length || !draft.targets.length){ alert(t().wt_choose); return; }
      draft.preview = await worktreeRequest('preview', project, {targets:draft.targets,config:config()});
      showResult(draft.preview); apply.disabled = !draft.preview.ok;
    } catch(e){ invalidate(); alert(t().error+e); }
  };
  apply.onclick = async () => {
    if(!draft.preview || !confirm(t().wt_confirm + claudeImpact())) return;
    apply.disabled = true;
    try{
      draft.preview = await worktreeRequest('apply', project, {targets:draft.targets,config:config()});
      showResult(draft.preview);
    } catch(e){ invalidate(); alert(t().error+e); }
  };
  save.onclick = async () => {
    if(!confirm(t().wt_auto_confirm + claudeImpact())) return;
    try{
      const r = await worktreeRequest('policy', project, {enabled:true,config:config()});
      if(!r.ok) alert(r.error || t().error); else await rerender();
    } catch(e){ alert(t().error+e); }
  };
  off.onclick = async () => {
    try{
      const r = await worktreeRequest('policy', project, {enabled:false});
      if(!r.ok) alert(r.error || t().error); else await rerender();
    } catch(e){ alert(t().error+e); }
  };
  container.appendChild(wrap);
}

function renderInstructionSync(container, panel){
  if(!panel.sync_project || (selectedProject && selectedProject !== panel.project_dir)) return;
  const button = document.createElement('button'); button.className = 'btn';
  button.textContent = t().instruction_sync_copy;
  button.onclick = async () => {
    if(selectedProject && selectedProject !== panel.project_dir) return;
    const request = t().instruction_sync_prompt(JSON.stringify(panel.sync_project));
    try {
      await navigator.clipboard.writeText(request);
      button.textContent = t().instruction_sync_copied;
    } catch(e) {
      window.prompt(t().instruction_sync_copy, request);
    }
  };
  container.appendChild(button);
}

function openSkillSetup(project, group, name, action){
  if(currentProjectDir !== project || (selectedProject && selectedProject !== project)) return;
  setupTarget = {project, group, name, action, focused: false};
  setupSharingOpen.add(project);
  if(action.kind === 'compare') setupSharingOpen.add(JSON.stringify([project, name]));
  selectTab('Skills (who can see them)');
  rerender();
}

function setupActionButton(project, group, name, action){
  const button = document.createElement('button'); button.className = 'btn';
  button.textContent = t()[action.kind === 'compare' ? 'group_compare_sources' : 'group_share_claude'];
  button.ariaLabel = `${button.textContent} ${name}`;
  button.onclick = () => openSkillSetup(project, group, name, action);
  return button;
}

function panelSub(summary, text){
  const sub = document.createElement('span'); sub.className = 'panel-sub'; sub.textContent = ' · ' + text; summary.appendChild(sub);
}
function renderSharingSetup(container, panel, instructions, groups){
  if(!instructions?.sync_project || (selectedProject && selectedProject !== panel.project_dir)) return;
  const details = document.createElement('details'); details.className = 'setup-tools';
  details.open = setupSharingOpen.has(panel.project_dir);
  details.ontoggle = () => {
    if(details.open) setupSharingOpen.add(panel.project_dir);
    else setupSharingOpen.delete(panel.project_dir);
  };
  const summary = document.createElement('summary'); summary.textContent = t().setup_share;
  panelSub(summary, t().setup_share_sub);
  details.appendChild(summary);
  const toolbar = document.createElement('div'); toolbar.className = 'panel-actions';
  const rules = document.createElement('button'); rules.className = 'btn'; rules.textContent = t().setup_rules;
  rules.onclick = () => { selectTab('Instructions & agents (read-only)'); rerender(); };
  toolbar.appendChild(rules);
  renderInstructionSync(toolbar, instructions);
  details.appendChild(toolbar);

  const byFolder = new Map();
  for(const skill of panel.rows.flatMap(row => row.skills)){
    const variants = byFolder.get(skill.folder) || new Map();
    if(!variants.has(skill.real_source) || skill.linkable) variants.set(skill.real_source, skill);
    byFolder.set(skill.folder, variants);
  }
  const projectSkills = panel.project_skill_options || {};
  for(const [folder, originals] of Object.entries(projectSkills)){
    const variants = byFolder.get(folder) || new Map();
    for(const original of originals){
      if(!variants.has(original.source)) variants.set(original.source, {name: folder, real_source: original.source});
    }
    byFolder.set(folder, variants);
  }
  let target = setupTarget?.project === panel.project_dir ? setupTarget : null;
  if(target?.action.kind === 'compare'){
    const fresh = (groups || []).find(group => group.name === target.group)?.setup_actions?.[target.name];
    if(fresh?.kind === 'compare' && fresh.source === target.action.source) target.action = fresh;
    else setupTarget = target = null;
  }
  if(target?.action.kind === 'compare'){
    const variants = byFolder.get(target.name) || new Map();
    for(const source of [target.action.source, ...target.action.alternatives]){
      if(!variants.has(source)) variants.set(source, {name: target.name, real_source: source});
    }
    byFolder.set(target.name, variants);
  }
  const list = document.createElement('div'); list.className = 'setup-skills';
  for(const [folder, variants] of byFolder){
    const entries = [...variants.values()];
    if(entries.length < 2 && !entries[0].linkable && !(folder in projectSkills)) continue;
    const line = document.createElement('div'); line.className = 'row';
    let focus = line;
    const skill = entries[0];
    if(entries.length > 1){
      const sources = document.createElement('details');
      const key = JSON.stringify([panel.project_dir, folder]);
      sources.open = setupSharingOpen.has(key);
      sources.ontoggle = () => {
        if(sources.open) setupSharingOpen.add(key);
        else setupSharingOpen.delete(key);
      };
      const heading = document.createElement('summary');
      heading.textContent = `${folder} · ${t().setup_sources}`;
      sources.appendChild(heading);
      focus = heading;
      for(const source of entries){
        const path = document.createElement('div'); path.className = 'setup-skill-path';
        path.textContent = source.real_source;
        sources.appendChild(path);
      }
      line.appendChild(sources);
    } else {
      const name = document.createElement('span'); name.textContent = skill.name;
      name.title = skill.real_source;
      line.appendChild(name);
      const states = Object.values(skill.share_states || {});
      const ready = states.length && states.every(s => ['linked', 'original'].includes(s));
      const blocked = !skill.linkable || skill.share_source !== skill.real_source || states.some(s => !['missing','linked','original'].includes(s));
      if(!blocked && !ready){
        const button = document.createElement('button'); button.className = 'btn';
        button.textContent = t().share_short;
        button.ariaLabel = `${t().share_short} ${skill.name}`;
        button.onclick = () => {
          if(currentProjectDir === panel.project_dir && (!selectedProject || selectedProject === panel.project_dir)){
            linkSkill(skill.id, true, button, skill.share_source);
          }
        };
        line.appendChild(button);
        focus = button;
      } else {
        const status = document.createElement('span'); status.className = 'tag';
        status.textContent = blocked ? t().setup_unlinked : t().share_done;
        line.appendChild(status);
      }
    }
    if(target?.name === folder && variants.has(target.action.source)){
      if(target.action.kind === 'enable_claude' && !panel.link_dirs.some(dir => dir.dir === '.claude/skills' && dir.on)){
        const settings = document.createElement('button'); settings.className = 'btn';
        settings.textContent = t().group_claude_settings;
        settings.onclick = () => container.querySelector('[data-skill-link=".claude/skills"]')?.focus();
        line.appendChild(settings);
        focus = settings;
      }
      list.prepend(line);
      if(!target.focused){
        if(focus === line) line.tabIndex = -1;
        requestAnimationFrame(() => {
          if(focus.isConnected && setupTarget === target){
            target.focused = true;
            focus.focus();
          }
        });
      }
    } else list.appendChild(line);
  }
  if(!list.childElementCount) list.textContent = t().setup_empty;
  details.appendChild(list);
  container.appendChild(details);
}

function renderSetupSave(container, panel, instructions){
  if(!instructions?.sync_project || (selectedProject && selectedProject !== panel.project_dir)) return;
  const actions = document.createElement('div'); actions.className = 'panel-actions';
  const open = document.createElement('button'); open.className = 'btn toolbar-end';
  open.textContent = t().group_snapshot;
  actions.appendChild(open);
  container.appendChild(actions);
  open.onclick = () => {
    if(container.querySelector('.setup-form')) return;
    const form = document.createElement('form'); form.className = 'setup-form';
    const name = document.createElement('input'); name.type = 'text'; name.required = true;
    const body = document.createElement('textarea'); body.rows = 3;
    const include = document.createElement('input'); include.type = 'checkbox';
    for(const [field, title] of [[name, t().setup_name], [body, t().setup_instructions], [include, t().setup_include_global]]){
      const label = document.createElement('label'); label.textContent = title;
      label.appendChild(field); form.appendChild(label);
    }
    const skills = document.createElement('fieldset');
    const legend = document.createElement('legend'); legend.textContent = t().setup_select_skills;
    skills.appendChild(legend);
    const choices = [];
    for(const [skill, variants] of Object.entries(panel.project_skill_options || {})){
      const label = document.createElement('label'); label.className = 'setup-choice';
      const pick = document.createElement('input'); pick.type = 'checkbox'; pick.value = skill;
      pick.disabled = variants.length !== 1;
      label.title = variants.map(v => v.source).join('\n');
      label.append(pick, document.createTextNode(' ' + skill));
      if(pick.disabled) label.appendChild(document.createTextNode(' · ' + t().setup_sources));
      else choices.push({pick, source: variants[0].source});
      skills.appendChild(label);
    }
    form.appendChild(skills);
    include.onchange = () => { skills.disabled = include.checked; };
    const save = document.createElement('button'); save.className = 'btn'; save.type = 'submit'; save.textContent = t().group_snapshot;
    const cancel = document.createElement('button'); cancel.className = 'btn'; cancel.type = 'button'; cancel.textContent = t().group_cancel_instructions;
    cancel.onclick = () => form.remove();
    const buttons = document.createElement('div'); buttons.className = 'panel-actions'; buttons.append(save, cancel);
    form.appendChild(buttons);
    form.onsubmit = async e => {
      e.preventDefault();
      const group = name.value.trim();
      if(!group || (selectedProject && selectedProject !== panel.project_dir)) return;
      save.disabled = true;
      polling = false;
      try {
        const request = {action: 'snapshot', group, project: panel.project_dir, instructions: body.value,
          project_only: !include.checked};
        if(request.project_only) request.selected_skills = Object.fromEntries(choices.filter(({pick}) => pick.checked).map(({pick, source}) => [pick.value, source]));
        const result = await postJSON('/api/group', request);
        if(!result.ok) alert(t().group_update_failed + (result.error || t().error));
        else {
          savedSetup = {project: panel.project_dir, group};
          form.remove();
          selectTab('Groups');
        }
      } catch(error){ alert(t().group_update_failed + error); }
      save.disabled = false;
      polling = true;
      await tick();
    };
    actions.after(form);
    name.focus();
  };
  // 그룹 탭의 저장 단추가 이 탭으로 보냈으면 폼을 바로 연다(그린 뒤에 열어야 입력 칸에 포커스가 간다).
  if(saveFormRequest === panel.project_dir){ saveFormRequest = ''; setTimeout(() => open.onclick(), 0); }
}

function renderGroupOutcome(container, group, project){
  const outcome = group.disk_outcome;
  if(!outcome) return;
  const status = group.status || {};
  // 디스크 상태 한 줄: 에이전트별 구성원 x/y와 지침 상태, 누락, 단추
  const strip = document.createElement('div'); strip.className = 'gc-disk';
  const label = document.createElement('b'); label.textContent = t().disk_outcome; strip.appendChild(label);
  const displayedActions = new Set();
  const missingBy = [];
  for(const [agent, check] of Object.entries(outcome)){
    const bad = check.missing.length || check.instructions === false;
    const el = agentDot(agent, bad ? ' no' : '');
    el.appendChild(document.createTextNode(` ${check.found}/${check.expected}`));
    if(check.instructions !== null) el.appendChild(document.createTextNode(` · ${t().setup_rules} ${t()[check.instructions ? 'disk_instructions_ok' : 'disk_instructions_missing']}`));
    strip.appendChild(el);
    if(check.missing.length){
      const missing = document.createElement('span'); missing.className = 'gc-miss';
      missing.textContent = `${shortAgent(agent)} ${t().disk_missing} · ${check.missing.join(', ')}`;
      missingBy.push(missing);
      for(const skill of check.missing){
        const action = group.setup_actions?.[skill];
        const claude = agent === 'Claude Code' && status.definition !== 'stale';
        if(displayedActions.has(skill) || !action || (action.kind !== 'compare' && !claude)) continue;
        missingBy.push(setupActionButton(project, group.name, skill, action));
        displayedActions.add(skill);
      }
    }
  }
  for(const el of missingBy) strip.appendChild(el);
  const button = (text, onclick) => {
    const b = document.createElement('button'); b.type = 'button'; b.className = 'gc-b gc-bs'; b.textContent = text;
    b.onclick = onclick; strip.appendChild(b); return b;
  };
  const members = group.members || [];
  const reapply = button(t().group_reapply, () => {
    if(currentProjectDir !== project || (selectedProject && selectedProject !== project)) return;
    const plugins = members.filter(m => m.kind === 'plugin').map(m => m.name).join(', ') || '-';
    if(confirm(t().assign_confirm(group.name, project, plugins, members.filter(m => m.kind === 'skill').length, !!group.instructions)))
      assignSet(group.name, reapply);
  });
  const matches = Object.values(outcome).every(check => !check.missing.length && check.instructions !== false);
  if(matches && status.definition === 'current' && status.last_apply === 'completed'
      && !['pending', 'conflict'].includes(status.instructions)){
    const verify = button(t().disk_verify_copy, async () => {
      if(currentProjectDir !== project || (selectedProject && selectedProject !== project)) return;
      const prompt = t().disk_verify_prompt(JSON.stringify(project), JSON.stringify(group.name));
      try { await navigator.clipboard.writeText(prompt); verify.textContent = t().instruction_sync_copied; }
      catch(error){ window.prompt(t().disk_verify_copy, prompt); }
    });
  }
  if(group.codex_command){
    const copy = button(t().group_codex_copy, async () => {
      try{ await navigator.clipboard.writeText(group.codex_command); copy.textContent = t().group_codex_copied; }
      catch(e){ window.prompt('', group.codex_command); }
    });
    copy.title = group.codex_command;
  }
  container.appendChild(strip);
}

function overviewGroupState(groups){
  const group = groups?.groups.find(candidate => candidate.assigned);
  const status = group?.status;
  if(!groups?.assigned) return 'overview_no_group';
  if(status?.error || status?.last_apply === 'partial') return 'overview_group_partial';
  if(status?.instructions === 'conflict') return 'group_instructions_conflict';
  if(status?.definition === 'stale') return 'group_definition_stale';
  if(status?.instructions === 'pending') return 'group_instructions_pending';
  if(Object.values(group?.disk_outcome || {}).some(check => check.missing.length || check.instructions === false))
    return 'disk_missing';
  return status?.definition === 'current' && status?.last_apply === 'completed'
    ? 'overview_group_applied' : 'group_definition_unknown';
}

// ---- 개요 탭 (#55): 숫자 타일 + 에이전트 활동 + 정리할 것 ----
// 이미 받은 패널(스킬·지침·그룹·헤드라인)로만 만든다. 새로 모으는 데이터는 없다.
let ovEventsOpen = false;
// 이름만 보인다. 같은 이름이 둘 이상이면 상위 폴더/이름. 전체 경로는 title에 둔다.
function missingFiles(paths){
  const base = x => x.split('/').pop();
  return paths.map(path => {
    const parts = path.split('/');
    const dup = paths.filter(x => base(x) === base(path)).length > 1;
    return {path, label: dup ? parts.slice(-2).join('/') : base(path)};
  });
}
function overviewModel(d, p, groups, sp){
  const project = p.project_dir;
  const skills = d.panels.find(x => x.title === 'Skills (who can see them)' && x.project_dir === project);
  const instr = d.panels.find(x => x.files && x.project_dir === project);
  const group = groups?.groups.find(g => g.assigned);
  const wt = sp?.worktrees;
  const sk = {all: 0, on: 0, manual: 0, off: 0, codex: 0};
  for(const row of skills?.rows || []) for(const s of row.skills || []){
    sk.all++;
    const k = skillStateOf(row, s); if(k) sk[k]++;
  }
  const files = instr?.files || [];
  return {
    branch: wt?.rows.find(r => r.path === project)?.branch || '',
    group: groups?.assigned ? {
      name: groups.assigned, found: !!group, state: overviewGroupState(groups),
      plugins: (group?.members || []).filter(m => m.kind === 'plugin').length,
      skills: (group?.members || []).filter(m => m.kind === 'skill').length,
      command: group?.codex_command || ''} : null,
    repoCount: wt?.can_apply ? wt.rows.filter(r => r.available).length : 0,
    load: sp?.load || null,
    skills: skills ? sk : null,
    ins: instr ? {have: files.filter(f => f.exists).length,
      related: files.reduce((n, f) => n + (f.related || []).length, 0),
      missing: missingFiles(files.filter(f => !f.exists).map(f => f.path))} : null,
    links: skills ? (skills.link_dirs || []).map(l => ({dir: l.dir, on: l.on})) : null,
  };
}
function overviewTodos(m, project, go){
  const out = [];
  if(m.ins){
    const n = m.ins.missing.length;
    out.push({bad: n > 0, text: n ? t().ov_todo_ins(n) : t().ov_todo_ins_ok, dim: m.ins.missing.slice(0, 3), more: n - 3,
      btn: n ? [t().ov_howto, () => go('Instructions & agents (read-only)', () => { insFilter = 'none'; })] : null});
  }
  if(m.skills){
    const n = m.skills.codex, command = m.group?.command;
    const btn = n && command ? [t().group_codex_copy, async b => {
      try{ await navigator.clipboard.writeText(command); b.textContent = t().group_codex_copied; }
      catch(e){ window.prompt('', command); }
    }] : null;
    out.push({bad: n > 0, text: n ? t().ov_todo_codex(n) : t().ov_todo_codex_ok, dim: '', btn});
  }
  if(m.links?.length){
    const off = m.links.filter(l => !l.on).map(l => l.dir);
    out.push({bad: off.length > 0, text: off.length ? t().ov_todo_link_off(off.join(', ')) : t().ov_todo_link_ok(m.links.map(l => l.dir).join(' · ')),
      dim: '', btn: off.length ? [t().ov_link_go, () => openSkillSetup(project, '', '', {kind: 'share'})] : null});
  }
  return out;
}
function renderOverview(container, activity, groups, m){
  if(!activity.registered){ renderActivity(container, activity); return; }
  const project = activity.project_dir;
  const go = (tab, before) => {
    if(currentProjectDir !== project || (selectedProject && selectedProject !== project)) return;
    before?.(); selectTab(tab); renderHeadline(); rerender();
  };
  const link = (text, tab, before) => {
    const a = gcEl('a', '', text); a.href = '#';
    a.onclick = e => { e?.preventDefault?.(); go(tab, before); };
    return a;
  };
  container.className = 'ov-page';
  const head = gcEl('div', 'ov-head');
  const title = gcEl('div', '');
  const h2 = gcEl('h2', '', baseName(project)); h2.title = project;
  const home = project.replace(/^\/Users\/[^/]+|^\/home\/[^/]+/, '~');
  const pathRow = gcEl('div', 'ov-pr');
  const pathEl = gcEl('span', 'ov-path', home); pathEl.title = project;
  pathRow.appendChild(pathEl);
  if(m.branch) pathRow.appendChild(gcEl('span', 'ov-br', t().ov_branch + ' ' + m.branch));
  title.append(h2, pathRow);
  head.appendChild(title);
  if(m.group?.found && m.repoCount){
    const label = t().ov_apply(m.repoCount, m.group.name);
    const apply = gcEl('button', 'gc-b gc-lg p', label); apply.type = 'button';
    apply.onclick = () => {
      if(currentProjectDir !== project || (selectedProject && selectedProject !== project)) return;
      if(confirm(t().group_repo_confirm(label, m.group.name))) assignSet(m.group.name, apply, 'repo');
    };
    head.appendChild(apply);
  }
  container.appendChild(head);

  // 숫자 타일 넷. 아래 줄에서 해당 탭으로 간다.
  const tile = (label, big, small) => {
    const el = gcEl('div', 'ov-st'); el.append(gcEl('span', 'ov-l', label), big, small); return el;
  };
  const value = (text, rest) => {
    const v = gcEl('span', 'ov-v', text); if(rest) v.appendChild(gcEl('small', '', rest)); return v;
  };
  const sub = (...parts) => {
    const el = gcEl('span', 'ov-d');
    parts.forEach((part, i) => { if(i) el.appendChild(document.createTextNode(' · ')); el.append(part); });
    return el;
  };
  const stats = gcEl('div', 'ov-stats');
  const g = m.group;
  const groupSub = sub(...[g?.found ? t().ov_grp_sub(g.plugins, g.skills) : null, link(t().ov_grp_link, 'Groups')].filter(Boolean));
  if(g && g.state !== 'overview_group_applied'){
    groupSub.prepend(gcEl('span', 'ov-bad', t()[g.state]), document.createElement('br'));
  }
  stats.appendChild(tile(t().ov_t_group, value(g ? g.name : t().overview_no_group), groupSub));
  const claude = m.load?.['Claude Code'], codex = m.load?.['Codex'];
  stats.appendChild(tile(t().ov_t_load,
    value(claude ? (claude.tokens === null ? t().hl_tok_na : t().hl_tok(claude.tokens)) : '—'),
    sub(document.createTextNode(t().ov_load_sub(codex?.tokens ?? null)))));
  const sk = m.skills;
  stats.appendChild(tile(t().ov_t_skills, value(sk ? sk.on : '—', sk ? ' / ' + sk.all : ''),
    sk ? sub(document.createTextNode(t().ov_skills_sub(sk.manual, sk.off)), link(t().ov_skills_link, 'Skills (who can see them)')) : sub()));
  const ins = m.ins;
  stats.appendChild(tile(t().ov_t_ins, value(ins ? ins.have : '—', ins ? t().ov_ins_related(ins.related) : ''),
    ins ? sub(document.createTextNode(t().ov_ins_sub(ins.missing.length)), link(t().ov_ins_link, 'Instructions & agents (read-only)')) : sub()));
  container.appendChild(stats);

  const two = gcEl('div', 'ov-two');
  const left = gcEl('section', 'ov-box'); left.ariaLabel = t().ov_agents;
  const lh = gcEl('div', 'ov-bh'); lh.appendChild(gcEl('h2', '', t().ov_agents));
  const live = document.createElement('div');
  left.append(lh, live);
  renderActivity(live, activity);

  const right = gcEl('section', 'ov-box'); right.ariaLabel = t().ov_todo;
  const todos = overviewTodos(m, project, go);
  const rh = gcEl('div', 'ov-bh'); rh.append(gcEl('h2', '', t().ov_todo), gcEl('span', 'r', t().ov_count(todos.filter(x => x.bad).length)));
  right.appendChild(rh);
  for(const todo of todos){
    const row = gcEl('div', 'ov-todo' + (todo.bad ? '' : ' ok'));
    const text = gcEl('span', 't', todo.text);
    if(todo.dim?.length){
      const dim = gcEl('span', 'ov-dim');
      todo.dim.forEach((f, i) => {
        if(i) dim.appendChild(document.createTextNode(', '));
        const name = gcEl('span', '', f.label); name.title = f.path; dim.appendChild(name);
      });
      if(todo.more > 0) dim.appendChild(document.createTextNode(' ' + t().ov_more(todo.more)));
      text.append(document.createTextNode(' '), dim);
    }
    row.append(gcEl('i', 'ov-i' + (todo.bad ? '' : ' ok')), text);
    if(todo.btn){
      const b = gcEl('button', 'gc-b b', todo.btn[0]); b.type = 'button';
      b.onclick = () => todo.btn[1](b);
      row.appendChild(b);
    }
    right.appendChild(row);
  }
  two.append(left, right);
  container.appendChild(two);
}

let openActivityConnection;
const ACTIVITY_WORKING = ['working', 'model_started', 'tool_started', 'tool_requested', 'approval_requested'];
function renderActivity(container, panel){
  container.replaceChildren();
  if(!panel.registered || panel.unavailable){
    const empty = document.createElement('div'); empty.className = 'empty';
    empty.textContent = panel.unavailable ? t().activity_unavailable : t().activity_project;
    container.appendChild(empty);
    return;
  }
  const agents = panel.providers;
  for(const [id, name] of Object.entries(agents)){
    const enabled = panel.enabled.includes(id);
    const expanded = openActivityConnection?.project === panel.project_dir && openActivityConnection.id === id;
    // 가장 최근 세션 하나만 한 줄로 보인다.
    const s = panel.sessions.filter(x => x.provider === id).sort((a, b) => b.at - a.at)[0];
    const working = enabled && s && ACTIVITY_WORKING.includes(s.state);
    const row = gcEl('div', 'ov-row'); row.dataset.agent = id;
    const chip = gcEl('span', 'gc-pill ' + (working ? 'ok' : 'off'), t()[working ? 'ov_st_work' : enabled ? 'ov_st_idle' : 'ov_st_off']);
    let text;
    if(!enabled) text = t().activity_unconnected;
    else if(!s) text = t().activity_empty;
    else {
      const words = [t().activity_states[s.state]];
      if(s.tool_kind) words.push(t().activity_tool_kinds[s.tool_kind]);
      if(s.children) words.push(t().activity_children(s.children));
      if(s.tools > 1 || (s.tools && !['tool_started', 'tool_requested'].includes(s.state))) words.push(t().activity_tools(s.tools));
      text = words.join(' · ');
    }
    const when = gcEl('time', '', enabled && s ? fmtTime(s.at) : '—');
    if(enabled && s) when.dateTime = new Date(s.at * 1000).toISOString();
    const connect = gcEl('button', 'gc-b', enabled ? t().activity_settings : t().activity_connect);
    connect.type = 'button'; connect.dataset.activityConnect = id;
    connect.setAttribute('aria-expanded', String(expanded));
    connect.onclick = () => {
      openActivityConnection = expanded ? null : {project: panel.project_dir, id};
      renderActivity(container, panel);
      container.querySelector(`[data-activity-connect="${id}"]`)?.focus();
    };
    row.append(gcEl('span', 'gc-dot ' + (enabled ? 'on' : 'off')), gcEl('b', '', name), chip, gcEl('span', 'ov-s', text), when, connect);
    container.appendChild(row);
    if(expanded){
      const ex = gcEl('div', 'ov-ex');
      const commands = document.createElement('pre'); commands.className = 'activity-commands';
      commands.setAttribute('aria-label', t().activity_connection);
      commands.tabIndex = 0;
      commands.textContent = enabled ? panel.commands[id].disable : panel.commands[id].enable;
      const guide = document.createElement('a'); guide.textContent = t().activity_guide;
      guide.href = 'https://github.com/ganggangstone/agent-hud/blob/main/docs/specs/2026-11-30-live-activity.md#connection';
      guide.target = '_blank'; guide.rel = 'noopener noreferrer';
      ex.append(commands, guide);
      container.appendChild(ex);
    }
  }
  if(panel.timeline?.length){
    const line = gcEl('div', 'ov-row ov-ev' + (ovEventsOpen ? ' open' : ''));
    const items = panel.timeline.map(e => fmtTime(e.at) + ' ' + [agents[e.provider], t().activity_states[e.kind], e.subject].filter(Boolean).join(' '));
    line.appendChild(gcEl('span', 'ov-evl', [t().activity_recent, ...items].join(' · ')));
    if(items.length > 2){
      const more = gcEl('button', 'gc-b', t()[ovEventsOpen ? 'ov_collapse' : 'ov_expand']); more.type = 'button';
      more.setAttribute('aria-expanded', String(ovEventsOpen));
      more.onclick = () => { ovEventsOpen = !ovEventsOpen; renderActivity(container, panel); };
      line.appendChild(more);
    }
    container.appendChild(line);
  }
}

// ---- 워크트리 탭: 워크트리 · 세션 · 단계를 목록과 시간 흐름(도식) 두 보기로 ----
// 두 보기는 같은 세션 목록과 선택한 세션, 아래 「단계별로 읽은 것」 띠를 함께 쓴다.
// 범위·필터·펼침·선택은 이 창에서만 유지한다(보기 선택만 wtbView로 기억).
let wtbRange = 3600, wtbFilter = 'all', wtbSelected = '', wtbEndedOpen = false, wtbIdleOpen = false;
// 6h·24h 도식의 쉬는 구간 접기는 기기별로 기억한다(기본은 접기).
const WTB_GAPS = 'agent-hud-wt-gaps';
let wtbGapsOpen = false;
try { wtbGapsOpen = localStorage.getItem(WTB_GAPS) === 'open'; } catch {}
const WTB_RANGES = [600, 3600, 10800, 21600, 86400];
const WTB_TICKS = {600: 120, 3600: 600, 10800: 1800, 21600: 3600, 86400: 14400};
const WTB_CHIPS = ['all', 'working', 'approval', 'none'];
const WTB_LAST = 4;   // 단계가 이보다 많으면 앞쪽을 +N으로 접는다
const SVGNS = 'http://www.w3.org/2000/svg';
const wtbKey = s => s.provider + ':' + s.session;
// 「소식 없음」: 서버가 unknown으로 주고 마지막 관측이 15분 넘게 지난 세션. 이벤트가 상한으로 밀려나 단계 선언만 남은 세션은
// at이 최근이어도 unknown으로 오므로 시각까지 본다. 점·글자·툴팁·접기·정렬·도식 꼬리가 모두 이 판정 하나를 쓴다.
const wtbQuiet = s => s.state === 'unknown' && Date.now() / 1000 - s.at > 15 * 60;
// 세션 종료와 소식 없음은 「종료된 세션」으로 함께 접되, 점 모양·상태 글자·도식 꼬리로 구별한다.
const wtbEnded = s => s.state === 'session_ended' || wtbQuiet(s);
const wtbSubOpen = new Set();   // 끝난 하위 에이전트를 펼친 세션(wtbKey)
// 하위 에이전트는 도는 것(도식에서는 보이는 범위 from에 걸친 것도)만 줄로 보이고 나머지는 세션마다 한 줄로 접는다.
function wtbSubRows(s, now, from = Infinity){
  const subs = s.subagent_list || [], show = sub => sub.end == null && !wtbEnded(s) || (sub.end ?? now) >= from;
  const folded = subs.filter(sub => !show(sub)).length, open = wtbSubOpen.has(wtbKey(s));
  return {subs: folded && open ? subs : subs.filter(show), folded, open};
}
const wtbSubToggle = s => { const k = wtbKey(s); if(!wtbSubOpen.delete(k)) wtbSubOpen.add(k); };
// 「끝났지만 아직 안 봄」: 이 브라우저 localStorage에 세션별 본 시각(s)을 둔다. 서버는 모른다.
// 기록이 없는 세션은 이 브라우저가 처음 연 시각(since)을 본 시각으로 써서 처음부터 온통 안 봄이 되지 않게 한다.
// 내장 브라우저에서 저장소가 막히면 이 창 안에서만 기억한다.
const WTB_SEEN = 'agent-hud-seen';
function wtbReadSeen(){
  try { const v = JSON.parse(localStorage.getItem(WTB_SEEN)); if(typeof v?.since === 'number' && v.s && typeof v.s === 'object') return v; } catch {}
  return null;
}
const wtbWriteSeen = v => { try { localStorage.setItem(WTB_SEEN, JSON.stringify(v)); } catch {} };
// 24시간 지난 본 시각은 다시 화면에 나올 세션의 것이 아니므로 지운다(숫자가 아닌 값도 함께).
function wtbPruneSeen(v){
  const old = Date.now() / 1000 - 86400;
  for(const k in v.s) if(!(v.s[k] >= old)) delete v.s[k];
  return v;
}
function wtbLoadSeen(){
  const v = wtbReadSeen();
  if(v) return wtbPruneSeen(v);
  const fresh = {since: Date.now() / 1000, s: {}};
  wtbWriteSeen(fresh);
  return fresh;
}
let wtbSeen = wtbLoadSeen();
const wtbUnseen = s => ['turn_ended', 'model_finished', 'session_ended'].includes(s.state) && s.at > (wtbSeen.s[wtbKey(s)] ?? wtbSeen.since);
// 줄을 고르면 그 세션의 마지막 관측 시각까지 본 것으로 적는다. 다른 창이 그새 쓴 기록을 덮지 않게
// 쓰기 직전에 저장소를 다시 읽어 세션마다 더 늦은 본 시각, since는 더 이른 값으로 합친다.
function wtbSee(s){
  const disk = wtbReadSeen(), key = wtbKey(s);
  if(disk){
    wtbSeen.since = Math.min(wtbSeen.since, disk.since);
    for(const k in disk.s) wtbSeen.s[k] = Math.max(wtbSeen.s[k] ?? 0, disk.s[k]);
  }
  wtbSeen.s[key] = Math.max(wtbSeen.s[key] ?? 0, s.at);
  wtbWriteSeen(wtbPruneSeen(wtbSeen));
}
// 상태점은 색과 함께 모양으로도 가른다: 승인 대기 ▲(a) · 작업 중 ●(w) · 대기 ○(i) · 소식 없음 점선 ○(u) · 종료 ■(e). 안 봄은 고리(new)를 더한다.
// 목록(wtb-sd)·도식(wtbSvgDot)·범례(wtbLegend)가 이 값 하나를 쓴다.
const wtbDot = s => s.state === 'approval_requested' ? 'a' : ACTIVITY_WORKING.includes(s.state) ? 'w' : wtbQuiet(s) ? 'u' : wtbEnded(s) ? 'e' : 'i';
// 안 봄은 어떤 모양이든 바깥에 원형 고리를 더 그린다(목록·범례의 고리와 같다).
function wtbSvgDot(parent, cx, cy, code){
  const cls = 'dot ' + code;
  if(code.includes('new')) svgEl(parent, 'circle', {cx, cy, r: 7.5, class: 'ring'});
  return code[0] === 'a' ? svgEl(parent, 'path', {d: `M${cx} ${cy - 5}l5 9h-10z`, class: cls})
    : code[0] === 'e' ? svgEl(parent, 'rect', {x: cx - 4, y: cy - 4, width: 8, height: 8, rx: 1, class: cls})
    : svgEl(parent, 'circle', {cx, cy, r: 4.5, class: cls});
}
function wtbLegend(){
  const el = gcEl('div', 'wtb-legend');
  for(const [code, label] of [['a', t().wtb_st_approval], ['w', t().ov_st_work], ['i', t().ov_st_idle], ['u', t().wtb_quiet], ['e', t().wtb_st_ended], ['i new', t().wtb_unseen]]){
    const item = el.appendChild(gcEl('span', ''));
    item.appendChild(gcEl('i', 'wtb-sd ' + code));
    item.appendChild(document.createTextNode(label));
  }
  return el;
}
const wtbMatch = {all: () => true, working: s => wtbDot(s) === 'w', approval: s => wtbDot(s) === 'a', none: s => !(s.stages || []).length};
function wtbStateWord(s){
  // 승인 대기만 얼마나 기다렸는지 붙인다. state_since가 없는 옛 응답은 마지막 관측 시각으로 어림한다.
  if(s.state === 'approval_requested') return t().wtb_st_approval + ' · ' + t().wtb_for(wtbLen(Date.now() / 1000 - (s.state_since ?? s.at)));
  if(ACTIVITY_WORKING.includes(s.state)) return [t().ov_st_work, s.tool_kind && t().activity_tool_kinds[s.tool_kind]].filter(Boolean).join(' · ');
  if(wtbQuiet(s)) return t().wtb_st_unknown(wtbLen(Date.now() / 1000 - s.at));
  if(s.state === 'unknown') return t().activity_states.unknown;   // 15분이 안 된 unknown(단계 선언만 남은 세션)
  return wtbEnded(s) ? t().wtb_st_ended : t().ov_st_idle;
}
const wtbHM = ts => new Date(ts * 1000).toLocaleTimeString(undefined, {hour: '2-digit', minute: '2-digit', hourCycle: 'h23'});
// 경과·길이 글자(단계 칩 옆 「N분째」, 소식 없음, 막대 툴팁, 아래 기록)는 모두 이것 하나로 쓴다.
// 원래 초가 1시간 이상이면 시간 단위(내림), 아니면 분(반올림하되 59분까지)이다.
const wtbLen = sec => sec >= 3600 ? t().wtb_hr(Math.floor(sec / 3600)) : t().wtb_min(Math.min(59, Math.max(0, Math.round(sec / 60))));
function wtbPath(path){
  const parts = path.replace(/^\/Users\/[^/]+|^\/home\/[^/]+/, '~').split('/');
  return parts.length > 4 ? parts[0] + '/…/' + parts.slice(-2).join('/') : parts.join('/');
}
// 급한 순서: 승인 대기 → 작업 중 → 대기 → 소식 없음 → 종료. 값은 서버(hud_activity/model.py _observe)가 주는 state 전부다.
// 15분이 안 된 unknown은 작업 중과 같은 순위다.
const WTB_RANK = {approval_requested: 0, working: 1, tool_started: 1, tool_requested: 1, model_started: 1, session_started: 1, unknown: 1,
  turn_ended: 2, model_finished: 2, session_ended: 4};
const wtbRank = s => wtbQuiet(s) ? 3 : WTB_RANK[s.state] ?? 3;
// 세션을 워크트리별로 묶는다. 급한 상태가 먼저, 같은 순위는 최근 순이고 워크트리 순서도 그 첫(가장 급한) 세션을 따른다.
function wtbLanes(p, sessions){
  const lanes = new Map();
  for(const s of [...sessions].sort((a, b) => wtbRank(a) - wtbRank(b) || b.at - a.at)){
    const path = s.worktree || p.project_dir;
    if(!lanes.has(path)){
      const row = (p.worktrees || []).find(w => w.path === path);
      lanes.set(path, {path, branch: row?.branch || s.branch || baseName(path), sessions: []});
    }
    lanes.get(path).sessions.push(s);
  }
  return [...lanes.values()];
}
// 단계 막대: 선언 전(none) · 지난 단계(done) · 지금 단계(cur). from보다 먼저 시작한 막대는 clipped.
function wtbBars(stages, start, end, live, from, idle){
  const bars = [];
  const add = (kind, label, a, b, task = '', progress = null) => { if(b >= from && b >= a) bars.push({kind, label, task, progress, start: a, end: b, clipped: a < from}); };
  const first = stages.length ? stages[0].start : end;
  if(!stages.length || first - start >= 1) add('none', stages.length ? t().wtb_before : idle, start, first);
  for(const st of stages) add(st.end == null && live ? 'cur' : 'done', st.stage, st.start, st.end ?? end, st.task, st.end == null && live ? st.progress : null);
  return bars;
}
// 세션 막대. 승인을 기다리는 동안은 마지막 관측부터 지금까지 빗금(wait)으로 잇는다.
function wtbSessionBars(s, from, now){
  const waiting = s.state === 'approval_requested', live = !wtbEnded(s);
  const bars = wtbBars(s.stages || [], s.start ?? s.at, live && !waiting ? now : s.at, live, from, wtbQuiet(s) ? t().wtb_chip_none : wtbStateWord(s));
  if(live && waiting && now >= from) bars.push({kind: 'wait', label: t().wtb_st_approval, tip: wtbStateWord(s), start: s.at, end: now, clipped: s.at < from});
  // 소식 없음은 마지막 관측부터 지금까지 점선 꼬리를 그어 「끝남」(막대가 그냥 멈춤)과 구별한다.
  if(wtbQuiet(s) && now >= from) bars.push({kind: 'unk', label: wtbStateWord(s), start: s.at, end: now, clipped: s.at < from});
  return bars;
}
function wtbSubBars(sub, s, from, now){
  const live = sub.end == null && !wtbEnded(s);
  return wtbBars(sub.stages || [], sub.start, sub.end ?? (live ? now : s.at), live, from, '');
}
// 아래 기록: 선택한 세션의 단계마다 시간·작업, 그 단계 동안 읽은 지침·스킬(읽은 순서, 같은 것은 한 번), 도구 호출 수, 띄운 하위 에이전트.
// end가 null이면 지금 진행 중인 칸이다.
function wtbBuckets(s){
  const stages = s.stages || [], live = !wtbEnded(s);
  const col = (stage, task, start, end, current, pre, progress) => ({stage, task, start, end, current, pre, progress, items: [], tools: 0, subs: []});
  const cols = stages.map(st => col(st.stage, st.task || '', st.start, st.end ?? (live ? null : s.at), live && st.end == null, false, st.progress));
  const pre = col(stages.length ? t().wtb_before : t().wtb_chip_none, '', s.start ?? s.at,
                  stages.length ? stages[0].start : live ? null : s.at, live && !stages.length, true);
  const at = ts => cols.findLast(c => ts >= c.start) || pre;
  for(const o of s.observations || []){
    const bucket = at(o.at);
    if(!bucket.items.some(x => x.kind === o.kind && x.subject === o.subject)) bucket.items.push(o);
  }
  for(const ts of s.tool_times || []) at(ts).tools++;
  for(const sub of s.subagent_list || []) at(sub.start).subs.push(sub);
  return (pre.items.length || pre.tools || pre.subs.length || !cols.length ? [pre] : []).concat(cols);
}
function renderWorktreeBoard(c, p){
  c.className = 'wtb-page';
  if(!p.registered || p.unavailable){ c.appendChild(gcEl('div', 'empty', p.unavailable ? t().activity_unavailable : t().activity_project)); return; }
  const now = Date.now() / 1000, sessions = p.sessions || [];
  const redraw = wtbRedraw;
  if(!sessions.some(s => wtbKey(s) === wtbSelected)) wtbSelected = sessions.length ? wtbKey(wtbLanes(p, sessions)[0].sessions[0]) : '';
  (wtbView === 'diagram' ? wtbDiagram : wtbList)(c, p, sessions, now, redraw);
  const selected = sessions.find(s => wtbKey(s) === wtbSelected);
  if(selected) c.appendChild(wtbStrip(selected, p));
}
// 세션을 고른다(본 것으로 적는다). at(단계 막대의 시작 시각)을 주면 다시 그린 뒤 아래 기록에서 그 시각이 든 단계 줄로
// 스크롤하고 잠깐 강조한다. 막대 시작은 단계 시작과 같고, 빗금·점선 꼬리는 그 시각이 든 단계로 간다.
// 맞는 줄이 없으면(읽은 것이 없어 기록에 「선언 전」 줄이 없는 세션의 선언 전 막대) 고르기만 한다.
function wtbPick(s, redraw, at){
  wtbSelected = wtbKey(s); wtbSee(s); redraw();
  if(at == null) return;
  const rows = [...document.querySelectorAll('.wtb-lr')], row = rows.findLast(r => +r.dataset.at <= at);
  if(!row) return;
  row.className = row.className.replace(/ flash/g, ''); void row.offsetWidth; row.className += ' flash';
  row.scrollIntoView({block: 'center', behavior: 'smooth'});
}
function wtbRedraw(){ polling = true; if(lastState) paintBody(lastState); }
// 세션을 고르고 그 줄(목록의 tr·도식의 g)을 화면 가운데로 스크롤한다. 필터가 그 세션을 가리면 「전체」로 돌린다.
function wtbReveal(s){
  if(!wtbMatch[wtbFilter](s)) wtbFilter = 'all';
  wtbPick(s, wtbRedraw);
  [...document.querySelectorAll('[data-session]')].find(el => (el.dataset?.session ?? el.getAttribute('data-session')) === wtbKey(s))
    ?.scrollIntoView({block: 'center', behavior: 'smooth'});
}
// 「a」 키: 워크트리 탭에서 다음 승인 대기 세션을 화면 순서대로 돌아가며 고른다. 글자를 치는 중이거나 ⌘·Ctrl·Alt를 함께 누르면 무시한다.
document.addEventListener('keydown', e => {
  const el = e.target;
  if(e.key !== 'a' || e.metaKey || e.ctrlKey || e.altKey || activeTab !== 'Worktrees'
     || ['INPUT', 'TEXTAREA', 'SELECT'].includes(el?.tagName) || el?.isContentEditable) return;
  const p = lastState?.panels.find(p => p.title === 'Worktrees');
  const list = p ? wtbLanes(p, p.sessions || []).flatMap(lane => lane.sessions).filter(s => s.state === 'approval_requested') : [];
  if(!list.length) return;
  e.preventDefault();
  wtbReveal(list[(list.findIndex(s => wtbKey(s) === wtbSelected) + 1) % list.length]);
});
// 새로 승인 대기가 된 세션을 페이지 안 토스트로 5초 알린다(알림 API·소리는 쓰지 않는다). 직전 갱신과 비교해 새로 생긴 것만 띄우고,
// 처음 받은 상태와 프로젝트를 바꾼 뒤 첫 상태는 기준으로만 삼는다. 같은 세션도 승인 대기 시작 시각(state_since, 없으면 at)이 바뀌면 새 알림이다.
// 탭이 숨겨진 동안 생긴 것은 보류했다가 다시 보일 때 아직 그 승인 대기인 것만 띄우고 그때부터 5초를 잰다. 누르면 워크트리 탭에서 그 세션을 고른다.
let wtbAsked = null, wtbToastBox = null, wtbHeld = [];
const wtbAskKey = s => wtbKey(s) + '@' + (s.state_since ?? s.at);
// 프로젝트를 바꾸면 이전 프로젝트의 토스트·보류분을 지우고 다음 상태를 새 기준으로 삼는다.
function wtbDropToasts(){ wtbAsked = null; wtbHeld = []; if(wtbToastBox) wtbToastBox.textContent = ''; }
function wtbShowToast(s){
  if(!wtbToastBox){ wtbToastBox = document.body.appendChild(gcEl('div', 'wtb-toasts')); wtbToastBox.role = 'status'; }
  const toast = wtbToastBox.appendChild(gcEl('button', 'wtb-toast', t().wtb_toast(s.task || t().wtb_no_task)));
  toast.type = 'button';
  toast.onclick = () => { toast.remove(); if(activeTab !== 'Worktrees'){ selectTab('Worktrees'); renderHeadline(); } wtbReveal(s); };
  setTimeout(() => toast.remove(), 5000);
}
function wtbToastApprovals(d){
  const p = d.panels.find(p => p.title === 'Worktrees');
  if(!p) return;
  if(wtbAsked && wtbAsked.project !== p.project_dir) wtbDropToasts();
  const waiting = (p.sessions || []).filter(s => s.state === 'approval_requested');
  const fresh = wtbAsked ? waiting.filter(s => !wtbAsked.keys.has(wtbAskKey(s))) : [];
  wtbAsked = {project: p.project_dir, keys: new Set(waiting.map(wtbAskKey))};
  if(document.hidden) wtbHeld.push(...fresh); else fresh.forEach(wtbShowToast);
}
document.addEventListener('visibilitychange', () => {
  if(document.hidden) return;
  const held = wtbAsked ? wtbHeld.filter(s => wtbAsked.keys.has(wtbAskKey(s))) : [];
  wtbHeld = [];
  held.forEach(wtbShowToast);
});
// 지금 단계 칩에 에이전트가 선언한 진행률(0~100)을 칩 배경 채움과 「NN%」 툴팁으로 보인다. 칩 폭은 그대로고, null이면 아무것도 하지 않는다.
// 지난 단계의 마지막 진행률은 끝난 뒤에는 맞지 않을 수 있어 보이지 않는다.
function wtbProgress(chip, progress){
  if(progress == null) return;
  chip.style.backgroundImage = `linear-gradient(90deg, color-mix(in srgb, currentColor 30%, transparent) ${progress}%, transparent ${progress}%)`;
  chip.title = [chip.title, progress + '%'].filter(Boolean).join(' · ');
}
function wtbTrail(stages, live, now){
  const el = gcEl('div', 'wtb-trail'), hidden = stages.length - WTB_LAST;
  if(hidden > 0){
    const more = gcEl('span', 'wtb-tr', '+' + hidden);
    more.title = stages.slice(0, hidden).map(st => st.stage).join(' › ');
    el.appendChild(more);
  }
  stages.slice(Math.max(0, hidden)).forEach((st, i) => {
    if(i || hidden > 0) el.appendChild(gcEl('span', 'wtb-ar', '›'));
    const current = live && st.end == null;
    const chip = el.appendChild(gcEl('span', 'wtb-tr ' + (current ? 'cur' : 'done'), st.stage));
    if(st.task) chip.title = st.task;
    if(current) wtbProgress(chip, st.progress);
    if(current) el.appendChild(gcEl('span', 'wtb-note', t().wtb_for(wtbLen(now - st.start))));
  });
  return el;
}
// 「안 봄 N」은 거르는 칩이 아니라 개수만 붙인다. N이 0이면 붙이지 않는다.
function wtbUnseenTag(parent, sessions){
  const unseen = sessions.filter(wtbUnseen).length;
  if(!unseen) return;
  const tag = parent.appendChild(gcEl('span', 'wtb-unseen')); tag.title = t().wtb_unseen_tip;
  tag.appendChild(gcEl('i', 'wtb-sd i new'));
  tag.appendChild(document.createTextNode(t().wtb_unseen + ' '));
  tag.appendChild(gcEl('b', '', String(unseen)));
}
// 종료된 세션 접기 줄. 목록과 도식이 같은 wtbEndedOpen을 써서 함께 접히고 펴진다. 접혀 있으면 그 안의 안 본 세션 수를 붙여 단서를 남긴다.
// 세션이 모두 종료인 워크트리 묶음은 접혀 있는 동안 통째로 숨기고 이 줄의 개수로만 센다(도식과 같다).
function wtbEndedFold(ended, redraw){
  const quiet = ended.filter(wtbQuiet).length, unseen = wtbEndedOpen ? 0 : ended.filter(wtbUnseen).length;
  const fold = gcEl('button', 'wtb-fold', t().wtb_ended(ended.length - quiet, quiet, unseen, wtbEndedOpen));
  fold.type = 'button'; fold.ariaExpanded = String(wtbEndedOpen);
  fold.onclick = () => { wtbEndedOpen = !wtbEndedOpen; redraw(); };
  return fold;
}
const wtbOpenOnly = sessions => wtbEndedOpen ? sessions : sessions.filter(s => !wtbEnded(s));
function wtbList(c, p, sessions, now, redraw){
  const head = gcEl('div', 'wtb-head');
  head.appendChild(gcEl('h1', '', t().wtb_title));
  const chips = gcEl('div', 'skt-chips');
  for(const k of WTB_CHIPS){
    const chip = gcEl('button', 'skt-chip' + (wtbFilter === k ? ' is-on' : ''), t()['wtb_chip_' + k] + ' ');
    chip.type = 'button';
    chip.appendChild(gcEl('b', '', String(sessions.filter(wtbMatch[k]).length)));
    chip.onclick = () => { wtbFilter = k; redraw(); };
    if(k === 'approval') chip.title = t().wtb_key_tip;
    chips.appendChild(chip);
  }
  wtbUnseenTag(chips, sessions);
  head.appendChild(chips);
  c.appendChild(head);
  c.appendChild(wtbLegend());
  const shown = sessions.filter(wtbMatch[wtbFilter]), ended = shown.filter(wtbEnded);
  const lanes = wtbLanes(p, wtbOpenOnly(shown));
  if(!lanes.length && !ended.length) c.appendChild(gcEl('div', 'empty', t().wtb_empty));
  else if(lanes.length){
    const wrap = gcEl('div', 'skt-wrap'), table = gcEl('table', 'wtb'), thead = gcEl('thead', ''), tbody = gcEl('tbody', '');
    const hr = gcEl('tr', '');
    for(const k of ['wtb_col_wt', 'wtb_col_session', 'wtb_col_stage']){ const th = gcEl('th', '', t()[k]); th.scope = 'col'; hr.appendChild(th); }
    thead.appendChild(hr); table.appendChild(thead); table.appendChild(tbody); wrap.appendChild(table);
    for(const lane of lanes) lane.sessions.forEach((s, i) => {
      const tr = gcEl('tr', [wtbKey(s) === wtbSelected ? 'sel' : '', wtbEnded(s) ? 'end' : ''].join(' ').trim());
      tr.dataset.session = wtbKey(s);
      tr.onclick = () => wtbPick(s, redraw);
      if(!i){
        const td = gcEl('td', 'wtb-wt'); td.rowSpan = lane.sessions.reduce((n, x) => { const r = wtbSubRows(x, now); return n + 1 + r.subs.length + (r.folded ? 1 : 0); }, 0);
        // '/' 뒤에서 줄을 바꿀 수 있게 <wbr>을 넣는다. 보이지 않는 문자는 복사한 글에 섞이므로 쓰지 않는다.
        const br = td.appendChild(gcEl('div', 'wtb-br'));
        lane.branch.split('/').forEach((part, i, all) => { const last = i === all.length - 1; br.appendChild(document.createTextNode(last ? part : part + '/')); if(!last) br.appendChild(document.createElement('wbr')); });
        const path = gcEl('div', 'wtb-path', wtbPath(lane.path)); path.title = lane.path; td.appendChild(path);
        tr.appendChild(td);
      }
      const who = gcEl('td', '');
      who.appendChild(gcEl('div', 'wtb-task' + (s.task ? '' : ' no'), s.task || t().wtb_no_task));
      const agent = gcEl('div', 'wtb-ag');
      agent.appendChild(gcEl('i', 'wtb-sd ' + wtbDot(s) + (wtbUnseen(s) ? ' new' : '')));
      agent.appendChild(gcEl('b', '', p.providers[s.provider] || s.provider));
      agent.appendChild(gcEl('span', '', wtbStateWord(s) + (s.branch && s.branch !== lane.branch ? ' · ' + s.branch : '')));
      if(wtbQuiet(s)) agent.title = t().wtb_unknown_tip;
      if(wtbUnseen(s)) agent.title = t().wtb_unseen_tip;
      who.appendChild(agent); tr.appendChild(who);
      const stage = gcEl('td', '');
      stage.appendChild((s.stages || []).length ? wtbTrail(s.stages, !wtbEnded(s), now) : gcEl('span', 'wtb-nosig', t().wtb_chip_none));
      tr.appendChild(stage);
      tbody.appendChild(tr);
      // 하위 에이전트는 세션 아래 줄로 들여 쓴다. 누르면 그 세션을 고른다.
      const subRows = wtbSubRows(s, now);
      for(const sub of subRows.subs){
        const live = sub.end == null && !wtbEnded(s), stages = sub.stages || [];
        const row = gcEl('tr', ['wtb-subrow', wtbKey(s) === wtbSelected ? 'sel' : '', live ? '' : 'end'].join(' ').trim());
        row.onclick = tr.onclick;
        const name = gcEl('td', '');
        name.appendChild(gcEl('div', 'wtb-task', '↳ ' + (sub.task || sub.type || t().wtb_sub)));
        const line = gcEl('div', 'wtb-ag');
        line.appendChild(gcEl('i', 'wtb-sd ' + (live ? 'w' : 'e')));
        if(sub.task && sub.type) line.appendChild(gcEl('b', '', sub.type));
        line.appendChild(gcEl('span', '', live ? t().ov_st_work : t().wtb_done));
        name.appendChild(line); row.appendChild(name);
        const trail = gcEl('td', '');
        trail.appendChild(stages.length ? wtbTrail(stages, live, now) : gcEl('span', 'wtb-nosig', t().wtb_chip_none));
        row.appendChild(trail);
        tbody.appendChild(row);
      }
      if(subRows.folded){
        const row = gcEl('tr', ['wtb-subrow', wtbKey(s) === wtbSelected ? 'sel' : ''].join(' ').trim()), td = gcEl('td', '');
        row.onclick = tr.onclick; td.colSpan = 2;
        const fold = td.appendChild(gcEl('button', 'wtb-fold', t().wtb_sub_ended(subRows.folded, subRows.open)));
        fold.type = 'button'; fold.ariaExpanded = String(subRows.open);
        fold.onclick = e => { e.stopPropagation(); wtbSubToggle(s); redraw(); };
        row.appendChild(td); tbody.appendChild(row);
      }
    });
    c.appendChild(wrap);
  }
  if(ended.length) c.appendChild(wtbEndedFold(ended, redraw));
  // 세션이 없는 워크트리는 개수만 보이고 누르면 펼친다.
  const busy = new Set(sessions.map(s => s.worktree || p.project_dir));
  const idle = (p.worktrees || []).filter(w => !busy.has(w.path));
  if(!idle.length) return;
  const fold = gcEl('button', 'wtb-fold', t().wtb_idle(idle.length, wtbIdleOpen));
  fold.type = 'button'; fold.ariaExpanded = String(wtbIdleOpen);
  fold.onclick = () => { wtbIdleOpen = !wtbIdleOpen; redraw(); };
  c.appendChild(fold);
  if(!wtbIdleOpen) return;
  const box = gcEl('div', 'wtb-idle');
  for(const w of idle){
    const row = gcEl('div', '');
    row.appendChild(gcEl('b', '', w.branch || t().wt_detached));
    const path = gcEl('span', 'wtb-path', wtbPath(w.path)); path.title = w.path; row.appendChild(path);
    box.appendChild(row);
  }
  c.appendChild(box);
}
function svgEl(parent, tag, attrs, text){
  const el = document.createElementNS(SVGNS, tag);
  for(const k in attrs) el.setAttribute(k, attrs[k]);
  if(text !== undefined) el.textContent = text;
  parent.appendChild(el);
  return el;
}
// SVG 글자는 줄바꿈이 없어 폭을 어림한다(한글 등은 1em, 나머지 0.6em).
const wtbWidth = (text, size) => [...text].reduce((w, ch) => w + (ch.codePointAt(0) > 0x2e80 ? size : size * .6), 0);
function wtbFit(text, px, size){
  const chars = [...text];
  if(wtbWidth(text, size) <= px) return text;
  while(chars.length && wtbWidth(chars.join('') + '…', size) > px) chars.pop();
  return chars.join('') + '…';
}
// 6h·24h 범위에서 모든 줄이 쉬는 구간을 접는다(Temporal 방식). spans는 그리는 막대들의 [시작, 끝]이다(소식 없음 점선 꼬리는 빼고 넘긴다).
// 쉬는 구간이 활성 시간 합의 10% 이상이고 그대로 그리면 48px보다 넓을 때만 접는다. 띠가 그림 폭의 절반을 넘지 않게 긴 구간부터 고른다.
const WTB_GAP_PX = 48;
function wtbGaps(spans, from, now, px){
  const merged = [];
  for(const [a, b] of spans.map(([a, b]) => [Math.max(a, from), Math.min(b, now)]).filter(([a, b]) => b > a).sort((u, v) => u[0] - v[0])){
    const last = merged.at(-1);
    if(last && a <= last[1]) last[1] = Math.max(last[1], b); else merged.push([a, b]);
  }
  const active = merged.reduce((n, [a, b]) => n + b - a, 0), gaps = [];
  let prev = from;
  for(const [a, b] of [...merged, [now, now]]){ if(a > prev) gaps.push([prev, a]); prev = Math.max(prev, b); }
  return gaps.filter(([a, b]) => active && b - a >= active * .1 && (b - a) / (now - from) * px > WTB_GAP_PX)
    .sort((u, v) => (v[1] - v[0]) - (u[1] - u[0])).slice(0, Math.floor(px / 2 / WTB_GAP_PX)).sort((u, v) => u[0] - v[0]);
}
// 시각 → x. 접은 구간은 48px 띠, 나머지 폭은 펼친 시간에 비례해 나눈다. 막대·하위 에이전트 줄·꼬리·눈금이 모두 이것 하나를 쓴다.
function wtbScale(from, now, X0, X1, gaps){
  const folded = gaps.reduce((n, [a, b]) => n + b - a, 0), k = (X1 - X0 - WTB_GAP_PX * gaps.length) / (now - from - folded);
  return ts => {
    ts = Math.min(Math.max(ts, from), now);
    let px = X0, t0 = from;
    for(const [a, b] of gaps){
      if(ts < a) break;
      px += (a - t0) * k;
      if(ts < b) return px + (ts - a) / (b - a) * WTB_GAP_PX;
      px += WTB_GAP_PX; t0 = b;
    }
    return px + (ts - t0) * k;
  };
}
function wtbDiagram(c, p, sessions, now, redraw){
  const ended = sessions.filter(wtbEnded), lanes = wtbLanes(p, wtbOpenOnly(sessions));
  // 그리는 폭을 본문 폭에 맞춰 글자가 줄지 않게 한다(좁으면 900에서 가로로 넘긴다).
  const W = Math.max(900, document.getElementById?.('app')?.clientWidth || 1232), X0 = 330, X1 = W - 22, from = now - wtbRange;
  const spans = wtbRange < 21600 ? [] : lanes.flatMap(lane => lane.sessions.flatMap(s => [
    ...wtbSessionBars(s, from, now), ...wtbSubRows(s, now, from).subs.flatMap(sub => wtbSubBars(sub, s, from, now))]))
    .filter(b => b.kind !== 'unk').map(b => [b.start, b.end]);
  const gaps = wtbGaps(spans, from, now, X1 - X0), x = wtbScale(from, now, X0, X1, wtbGapsOpen ? [] : gaps);
  const head = gcEl('div', 'wtb-head');
  head.appendChild(gcEl('h1', '', t().wtb_diagram_title));
  wtbUnseenTag(head, sessions);
  if(ended.length) head.appendChild(wtbEndedFold(ended, redraw));
  if(gaps.length){
    const fold = head.appendChild(gcEl('button', 'wtb-fold', t().wtb_gaps(wtbGapsOpen)));
    fold.type = 'button'; fold.ariaPressed = String(!wtbGapsOpen);
    fold.onclick = () => { wtbGapsOpen = !wtbGapsOpen; try { localStorage.setItem(WTB_GAPS, wtbGapsOpen ? 'open' : 'fold'); } catch {} redraw(); };
  }
  head.appendChild(segControl(WTB_RANGES.map(key => ({key, label: t().wtb_ranges[key], cls: 'm'})), wtbRange, key => { wtbRange = key; redraw(); }));
  c.appendChild(head);
  if(!lanes.length){ if(!ended.length) c.appendChild(gcEl('div', 'empty', t().wtb_empty)); return; }
  c.appendChild(wtbLegend());
  const wrap = gcEl('div', 'wtb-dia');
  const svg = svgEl(wrap, 'svg', {role: 'img', 'aria-label': t().wtb_axis});
  const pattern = svgEl(svgEl(svg, 'defs', {}), 'pattern', {id: 'wtb-hatch', width: 6, height: 6, patternUnits: 'userSpaceOnUse', patternTransform: 'rotate(45)'});
  svgEl(pattern, 'rect', {width: 6, height: 6, class: 'h1'});
  svgEl(pattern, 'rect', {width: 3, height: 6, class: 'h2'});
  const ticks = svgEl(svg, 'g', {}), gapBack = svgEl(svg, 'g', {class: 'gap-bg'});   // 접은 구간 띠 배경은 막대·꼬리 뒤에 둔다
  svgEl(svg, 'text', {x: 24, y: 16, class: 'hd'}, t().wtb_axis);
  // 막대 안에 이름이 안 들어가면 오른쪽 room(같은 줄 다음 막대의 시작, 없으면 X1) 앞까지 들어갈 때 막대 오른쪽에,
  // 아니면 왼쪽 floor(앞 막대와 그 이름이 끝나는 곳, 없으면 X0) 뒤에 들어갈 때 막대 왼쪽에 쓴다. 이 막대와 이름이 끝나는 x를 돌려준다.
  const bar = (g, b, top, height, small, room, floor, pick) => {
    const left = x(b.start), width = Math.max(3, x(b.end) - left);
    const rect = svgEl(g, 'rect', {x: left, y: top, width, height, class: 'bar ' + b.kind});
    rect.onclick = e => { e.stopPropagation(); pick(b.start); };
    const end = b.end >= now - 1 ? t().wtb_now : wtbHM(b.end);
    svgEl(rect, 'title', {}, `${b.task ? b.task + ' · ' : ''}${b.tip || b.label || t().wtb_before} · ${wtbHM(b.start)}–${end} · ${wtbLen(b.end - b.start)}${b.progress == null ? '' : ' · ' + b.progress + '%'}`);
    const arrow = b.clipped ? 10 : 0;
    if(b.clipped) svgEl(g, 'path', {d: `M${left + 3} ${top + height / 2}l6 -4v8z`, class: 'clip ' + b.kind});
    const w = b.label ? wtbWidth(b.label, small ? 11 : 12) : 0, cls = 'lbl ' + b.kind + (small ? ' sm' : '');
    if(b.label && w + 10 + arrow <= width)
      svgEl(g, 'text', {x: left + arrow + (width - arrow) / 2, y: top + height / 2 + 4, class: cls}, b.label);
    else if(b.label && left + width + 4 + w <= room){
      svgEl(g, 'text', {x: left + width + 4, y: top + height / 2 + 4, class: cls + ' out'}, b.label);
      return left + width + 4 + w;
    }
    else if(b.label && left - 4 - w >= floor)
      svgEl(g, 'text', {x: left - 4, y: top + height / 2 + 4, class: cls + ' out left'}, b.label);
    return left + width;
  };
  let y = 30;
  for(const lane of lanes){
    svgEl(svg, 'rect', {x: 12, y, width: W - 24, height: 22, class: 'lane'});
    svgEl(svgEl(svg, 'text', {x: 24, y: y + 15, class: 'br'}, wtbFit(lane.branch, X0 - 36, 13)), 'title', {}, lane.path);
    y += 26;
    for(const s of lane.sessions){
      const {subs, folded, open} = wtbSubRows(s, now, from), h = 34 + 24 * (subs.length + (folded ? 1 : 0));
      const g = svgEl(svg, 'g', {class: 'row', 'data-session': wtbKey(s)});
      const pick = at => wtbPick(s, redraw, at);
      g.onclick = () => pick();
      svgEl(g, 'rect', {x: 12, y, width: W - 24, height: h, class: wtbKey(s) === wtbSelected ? 'sel' : 'hit'});
      const unseen = wtbUnseen(s), dot = wtbSvgDot(g, 30, y + 13, wtbDot(s) + (unseen ? ' new' : ''));
      if(wtbQuiet(s) || unseen || s.state === 'approval_requested')
        svgEl(dot, 'title', {}, unseen ? t().wtb_unseen_tip : wtbQuiet(s) ? t().wtb_unknown_tip : wtbStateWord(s));
      const task = svgEl(g, 'text', {x: 42, y: y + 17, class: 'task' + (s.task ? '' : ' no')}, wtbFit(s.task || t().wtb_no_task, X0 - 54, 13));
      svgEl(task, 'title', {}, s.task || t().wtb_no_task);
      svgEl(g, 'text', {x: 42, y: y + 31, class: 'pt'}, p.providers[s.provider] || s.provider);
      const room = (bars, i) => i + 1 < bars.length ? x(bars[i + 1].start) : X1;
      let edge = X0;
      wtbSessionBars(s, from, now).forEach((b, i, bars) => { edge = bar(g, b, y + 5, 24, false, room(bars, i), edge, pick); });
      subs.forEach((sub, i) => {
        const top = y + 37 + 24 * i, bars = wtbSubBars(sub, s, from, now);
        svgEl(g, 'text', {x: 58, y: top + 13}, wtbFit('↳ ' + (sub.task || sub.type || t().wtb_sub), X0 - 70, 12));
        if(bars.length) svgEl(g, 'path', {d: `M${x(sub.start)} ${y + 29}V${top + 7}q0 2 6 2`, class: 'conn'});
        let edge = X0;
        bars.forEach((b, j) => { edge = bar(g, b, top, 18, true, room(bars, j), edge, pick); });
      });
      if(folded){
        const fold = svgEl(g, 'text', {x: 58, y: y + 37 + 24 * subs.length + 13, class: 'pt', cursor: 'pointer'}, t().wtb_sub_ended(folded, open));
        fold.onclick = e => { e.stopPropagation(); wtbSubToggle(s); redraw(); };
      }
      y += h + 4;
    }
  }
  // 눈금은 접은 구간 안과 앞 눈금 글자에 너무 붙는 자리는 건너뛴다.
  const tz = new Date().getTimezoneOffset() * 60, step = WTB_TICKS[wtbRange], shut = wtbGapsOpen ? [] : gaps;
  let last = -Infinity;
  for(let ts = Math.ceil((from - tz) / step) * step + tz; ts < now - step / 4; ts += step){
    if(shut.some(([a, b]) => ts >= a && ts <= b) || x(ts) - last < 40) continue;
    last = x(ts);
    svgEl(ticks, 'line', {x1: x(ts), y1: 26, x2: x(ts), y2: y, class: 'tick'});
    svgEl(ticks, 'text', {x: x(ts), y: 16, class: 'pt', 'text-anchor': 'middle'}, wtbHM(ts));
  }
  // 접은 구간: 48px 띠 배경은 줄들 뒤(gapBack)에 깔고, 지그재그 선과 쉰 길이 글자만 위에 얹어 소식 없음 꼬리·글자를 가리지 않는다.
  const zig = (px, y0, y1) => { let d = `M${px} ${y0}`; for(let i = 0, yy = y0; yy < y1; i++) d += `L${px + (i % 2 ? -3 : 3)} ${yy = Math.min(yy + 6, y1)}`; return d; };
  for(const [a, b] of shut){
    const l = x(a), band = svgEl(svg, 'g', {class: 'gap'});
    svgEl(gapBack, 'rect', {x: l, y: 26, width: WTB_GAP_PX, height: y - 26});
    svgEl(band, 'path', {d: zig(l + 6, 26, y) + zig(l + WTB_GAP_PX - 6, 26, y).replace('M', ' M')});
    svgEl(band, 'text', {x: l + WTB_GAP_PX / 2, y: (26 + y) / 2 + 4, class: 'pt', 'text-anchor': 'middle'}, wtbLen(b - a));
  }
  svgEl(svg, 'line', {x1: X1, y1: 26, x2: X1, y2: y, class: 'now'});
  svgEl(svg, 'text', {x: X1 - 4, y: y + 14, class: 'pt nowt'}, t().wtb_now);
  svg.setAttribute('viewBox', `0 0 ${W} ${y + 20}`);
  c.appendChild(wrap);
}
function wtbStrip(s, p){
  const box = gcEl('section', 'wtb-det'), now = Date.now() / 1000; box.ariaLabel = t().wtb_reads;
  box.appendChild(gcEl('h2', '', [wtbLanes(p, [s])[0].branch, s.task || t().wtb_no_task, t().wtb_reads].join(' · ')));
  const log = gcEl('div', 'wtb-log');
  for(const bucket of wtbBuckets(s)){
    const row = gcEl('div', 'wtb-lr' + (bucket.current ? ' cur' : ''));
    row.dataset.at = bucket.start;
    const when = gcEl('div', 'wtb-when', `${wtbHM(bucket.start)}–${bucket.end == null ? t().wtb_now : wtbHM(bucket.end)}`);
    when.appendChild(gcEl('span', '', wtbLen((bucket.end ?? now) - bucket.start)));
    row.appendChild(when);
    const body = gcEl('div', 'wtb-lb'), head = gcEl('div', 'wtb-lh');
    const chip = head.appendChild(gcEl('span', 'wtb-tr' + (bucket.current ? ' cur' : bucket.pre ? '' : ' done'), bucket.stage));
    if(bucket.current) wtbProgress(chip, bucket.progress);
    if(bucket.task) head.appendChild(gcEl('b', '', bucket.task));
    body.appendChild(head);
    if(bucket.items.length){
      const reads = gcEl('div', 'wtb-reads');
      for(const o of bucket.items){
        const instruction = o.kind === 'instruction_loaded';
        reads.appendChild(gcEl('span', 'wtb-f' + (instruction ? ' mono' : ''),
          instruction ? o.subject : o.kind === 'skill_invoked' ? t().wtb_invoked(o.subject) : t().wtb_read(o.subject)));
      }
      body.appendChild(reads);
    }
    const note = [bucket.tools && t().activity_tools(bucket.tools), bucket.current && wtbStateWord(s)].filter(Boolean).join(' · ');
    if(note || !(bucket.items.length || bucket.subs.length)) body.appendChild(gcEl('span', 'wtb-note', note || '—'));
    for(const sub of bucket.subs){
      const live = sub.end == null && !wtbEnded(s), names = (sub.stages || []).map(st => st.stage).join(' › ');
      body.appendChild(gcEl('div', 'wtb-sl', ['↳ ' + (sub.task || sub.type || t().wtb_sub), names, live ? t().ov_st_work : t().wtb_done].filter(Boolean).join(' · ')));
    }
    row.appendChild(body);
    log.appendChild(row);
  }
  box.appendChild(log);
  return box;
}
// ---- 스킬 탭 (#52): 고정 열 표 ----
let skillFilter = 'all';
const SKILL_CHIPS = ['all', 'on', 'manual', 'off', 'codex'];
// 스킬 하나가 지금 어느 칸(칩)에 드는지. null이면 이 화면에서 바꿀 수 없는 스킬이라 "전체"에만 센다.
// name-only는 이름 칠 때만 쪽에 센다(둘 다 설명을 통째로 싣지 않는다).
function skillStateOf(row, s){
  if(s.fixed) return 'codex';
  if(row.enabled !== null) return !row.enabled ? 'off' : s.manual_only ? 'manual' : 'on';
  if(s.enabled === undefined) return null;
  const st = skillSwitch(s).st;
  return st === 'name_only' ? 'manual' : st;
}
function agentDot(a, cls, title){
  const el = document.createElement('span'); el.className = 'skt-a' + cls;
  el.appendChild(document.createElement('i'));
  el.appendChild(document.createTextNode(shortAgent(a)));
  if(title) el.title = title;
  return el;
}
// 세그먼트 컨트롤. 누르면 그 값으로 바로 정한다(돌려 가며 바꾸지 않는다).
function segControl(options, current, pick){
  const seg = document.createElement('div'); seg.className = 'skt-seg';
  for(const o of options){
    const b = document.createElement('button');
    b.className = o.key === current ? ('is-on ' + (o.cls || '')).trim() : '';
    b.textContent = o.label; b.ariaPressed = String(o.key === current);
    if(o.title) b.title = o.title;
    b.disabled = !!o.disabled;
    b.onclick = e => { e.stopPropagation(); if(o.key !== current) pick(o.key, b); };
    seg.appendChild(b);
  }
  return seg;
}
function shareSwitch(on, title, label, pick){
  const b = document.createElement('button');
  b.className = 'skt-sw' + (on ? ' is-on' : '');
  b.role = 'switch'; b.ariaChecked = String(on); b.ariaLabel = label;
  if(title) b.title = title;
  b.onclick = e => { e.stopPropagation(); pick(b); };
  return b;
}
// CSS만으로 열리는 ? 말풍선. 마우스를 올리거나 키보드로 포커스하면 보인다.
function tipMark(text, right){
  const q = document.createElement('span'); q.className = 'tipq' + (right ? ' r' : ''); q.tabIndex = 0;
  q.appendChild(document.createTextNode('?'));
  const b = document.createElement('span'); b.className = 'tipb'; b.role = 'tooltip'; b.textContent = text;
  q.appendChild(b); return q;
}
function sktRow(tbody, cls){
  const tr = document.createElement('tr'); if(cls) tr.className = cls;
  tbody.appendChild(tr); return tr;
}
function sktCell(tr, cls){
  const td = document.createElement('td'); if(cls) td.className = cls;
  tr.appendChild(td); return td;
}
function sktFullRow(tbody, node){
  const tr = sktRow(tbody, ''); const td = sktCell(tr, ''); td.colSpan = 5; td.appendChild(node); return tr;
}
// 설명 한 줄. 잘렸으면 「전체 보기」로 아래에 전체 글을 연다(열려 있는 동안 갱신을 멈춘다).
function skillSubLine(tbody, text, full){
  const sub = document.createElement('div'); sub.className = 'skt-sub skt-desc'; sub.title = full;
  const line = document.createElement('span'); line.textContent = text; sub.appendChild(line);
  if(full && (full.length > 60 || text !== full)){
    const more = document.createElement('span'); more.className = 'skt-more clickable'; more.textContent = t().read_full_short;
    more.title = t().read_full_tip;
    const dbox = document.createElement('div'); dbox.className = 'content'; dbox.textContent = full;
    const dtr = sktFullRow(tbody, dbox); dtr.hidden = true;
    more.onclick = e => {
      e.stopPropagation();
      const opening = !dbox.classList.contains('open');
      dbox.classList.toggle('open'); dtr.hidden = !opening;
      polling = !opening;
      if(!opening) tick();
    };
    sub.appendChild(more);
  }
  return sub;
}
function skillRowTable(tbody, p, row, s, indent){
  const isPlugin = row.enabled !== null;
  const agents = p.agents || [];
  const tr = sktRow(tbody, '');
  const nameTd = sktCell(tr, indent ? 'skt-indent' : '');
  const name = document.createElement('div'); name.className = 'skt-name' + (indent ? ' skt-child' : '');
  name.textContent = s.name;
  const ttag = tokTag(s, p.tokens);
  if(ttag) name.appendChild(ttag);
  if((s.issues||[]).length){
    // 명세 위반이지 로드 실패가 아니다. 표현을 그렇게 유지할 것.
    const w = document.createElement('span'); w.className = 'warn';
    w.textContent = t().spec_issue;
    w.title = s.issues.map(i => (t().issue[i.code] || (x=>i.code))(i)).join('\n');
    name.appendChild(w);
  }
  nameTd.appendChild(name);
  const full = s.desc || '';
  const plugin = s.fixed ? ((s.roots||[])[0] || '').replace(/^Codex plugin /, '') : '';
  nameTd.appendChild(skillSubLine(tbody, s.fixed ? t().fixed_codex_sub(plugin) : full, full));
  sktCell(tr, 'skt-tok');
  const agTd = sktCell(tr, ''); const ag = document.createElement('div'); ag.className = 'skt-ag';
  for(const a of agents){
    // 스위치로 끈 스킬은 Claude Code가 읽지 않는다. 폴더를 볼 수 있어도 꺼진 것으로 그린다.
    const on = (s.agents||[]).includes(a) && !(a === 'Claude Code' && s.enabled === false);
    ag.appendChild(agentDot(a, on ? '' : ' no', on ? t().badge_on_tip(a) : t().badge_off_tip(a)));
  }
  agTd.appendChild(ag);
  const stateTd = sktCell(tr, '');
  const fixedHelp = fixedSkillHelp(stateTd, s);
  if(!fixedHelp && !isPlugin && s.enabled !== undefined){
    // 플러그인 밖 스킬만 상태 컨트롤이 있다. 플러그인 스킬은 플러그인째 켜고 끈다.
    const st = skillSwitch(s).st;
    const tip = s.manual_only && st === 'manual' ? t().skill_manual_md_tip
      : { on: t().skill_on_tip, name_only: t().skill_name_only_tip, manual: t().skill_manual_tip, off: t().skill_off_tip }[st];
    const opts = [
      {key: 'on', label: t().on, disabled: !!s.manual_only, title: st === 'on' ? tip : (s.manual_only ? t().skill_manual_md_tip : '')},
      {key: 'manual', label: t().manual, cls: 'm', title: st === 'manual' ? tip : ''},
      {key: 'off', label: t().off, cls: 'x', title: st === 'off' ? tip : ''}];
    if(st === 'name_only') opts.push({key: 'name_only', label: t().name_only, cls: 'x', title: tip});
    const value = {on: 'on', manual: 'user-invocable-only', off: 'off'};
    stateTd.appendChild(segControl(opts, st, (k, b) => toggleSkill(s.name, value[k], b)));
  }
  const shareTd = sktCell(tr, '');
  if(s.linkable){
    // 섹션과 같은 말이면 글자를 반복하지 않는다. 뱃지와 같은 규칙.
    const miss = (s.missing||[]).map(shortAgent);
    shareTd.appendChild(shareSwitch(!!s.shared, miss.length ? t().share_to(miss) : t().share_done,
      t().share_short + ' ' + s.name, b => linkSkill(s.id, !s.shared, b)));
  }
  if(fixedHelp) sktFullRow(tbody, fixedHelp).className = 'skt-help';
}
function pluginRowTable(tbody, p, row, shown){
  const agents = p.agents || [];
  const key = row.name;
  const skills = row.skills || [];
  const hasSkills = skills.length > 0;
  const st = row.section_state || {};
  const tr = sktRow(tbody, hasSkills ? 'clickable' : '');
  const nameTd = sktCell(tr, '');
  const name = document.createElement('div'); name.className = 'skt-name';
  const label = document.createElement('span');
  label.textContent = (hasSkills ? (skillsOpen[key] ? '▾ ' : '▸ ') : '') + row.name;
  label.title = row.source ? t().from + row.source : '';
  name.appendChild(label);
  for(const g of (row.modes||[])){
    const gtag = document.createElement('span'); gtag.className = 'skt-gtag clickable'; gtag.textContent = t().grp_tag(g);
    gtag.onclick = e => { e.stopPropagation(); selectTab('Groups'); rerender(); };
    name.appendChild(gtag);
  }
  nameTd.appendChild(name);
  // 버전 · 스킬 수 · 함께 든 구성요소. 구성요소 표시는 체크(공유 스위치)가 스킬만 옮긴다는 걸 알려 준다.
  const sub = document.createElement('div'); sub.className = 'skt-sub';
  const parts = [];
  parts.push(document.createTextNode('v' + row.version));
  if(hasSkills) parts.push(document.createTextNode(t().skills_count(skills.length)));
  for(const comp of (row.components||[])){
    const tag = document.createElement('span');
    tag.className = 'comp' + (comp.portable ? '' : ' stays');
    const cl = t().comp[comp.name] || comp.name;
    tag.textContent = t().comp_count(cl, comp.n || 1);
    tag.title = t().comp_tip(cl);
    parts.push(tag);
  }
  parts.forEach((n, i) => { if(i) sub.appendChild(document.createTextNode(' · ')); sub.appendChild(n); });
  nameTd.appendChild(sub);
  const tokTd = sktCell(tr, 'skt-tok');
  const nums = p.tokens && p.tokens.state === 'ok' ? skills.map(x => x.tokens).filter(n => typeof n === 'number') : [];
  tokTd.textContent = nums.length ? nums.reduce((a, b) => a + b, 0).toLocaleString() : '—';
  const agTd = sktCell(tr, ''); const ag = document.createElement('div'); ag.className = 'skt-ag';
  for(const a of agents){
    const v = st[a] || 'none';
    ag.appendChild(agentDot(a, v === 'all' ? '' : v === 'some' ? ' partial' : ' no',
      v === 'all' ? t().badge_on_tip(a) : v === 'some' ? t().partly(a) : t().badge_off_tip(a)));
  }
  agTd.appendChild(ag);
  const stateTd = sktCell(tr, '');
  stateTd.appendChild(segControl([
    {key: 'on', label: t().plugin_seg_on, title: row.enabled ? t().plugin_on_tip : ''},
    {key: 'off', label: t().plugin_seg_off, cls: 'x', title: row.enabled ? '' : t().plugin_off_tip}],
    row.enabled ? 'on' : 'off', (k, b) => toggle(row.name, k === 'on', b)));
  const shareTd = sktCell(tr, '');
  const ids = skills.filter(x => x.linkable).map(x => x.id);
  if(ids.length){
    const miss = agents.filter(a => (st[a] || 'none') !== 'all');
    shareTd.appendChild(shareSwitch(skills.every(x => x.shared), miss.length ? t().share_to(miss.map(shortAgent)) : t().share_done,
      t().share_short + ' ' + row.name, b => linkSkill(ids, !skills.every(x => x.shared), b)));
  }
  if(hasSkills) tr.onclick = e => { if(!e.target.closest('button,.skt-gtag')){ skillsOpen[key] = !skillsOpen[key]; rerender(); } };
  if(skillsOpen[key]){
    if(hasSkills) for(const s of shown) skillRowTable(tbody, p, row, s, true);
    else { const note = document.createElement('div'); note.className = 'note'; note.textContent = t().no_skills_found; sktFullRow(tbody, note); }
  }
}
function renderSkillsTab(c, p, d){
  c.className = 'skills-tab';
  const instructions = d.panels.find(panel => panel.files);
  const rows = p.rows || [];
  const counts = {all: 0, on: 0, manual: 0, off: 0, codex: 0};
  for(const row of rows) for(const s of row.skills || []){
    counts.all++;
    const k = skillStateOf(row, s); if(k) counts[k]++;
  }
  const keep = (row, s) => skillFilter === 'all' || skillStateOf(row, s) === skillFilter;

  // 머리 줄: 제목 + 개수·토큰 + 필터 칩
  const head = document.createElement('div'); head.className = 'skills-head';
  const h1 = document.createElement('h1'); h1.textContent = t().title_skills; head.appendChild(h1);
  renderTokens(head, p.tokens, p.agents);
  const chips = document.createElement('div'); chips.className = 'skt-chips';
  for(const k of SKILL_CHIPS){
    const chip = document.createElement('button'); chip.className = 'skt-chip' + (skillFilter === k ? ' is-on' : '');
    chip.textContent = (k === 'all' ? t().chip_all : k === 'codex' ? t().fixed_codex : t()[k]) + ' ';
    const n = document.createElement('b'); n.textContent = counts[k]; chip.appendChild(n);
    chip.onclick = () => { skillFilter = k; if(lastState) paintBody(lastState); };
    chips.appendChild(chip);
  }
  head.appendChild(chips);
  c.appendChild(head);

  // 접이식 패널 둘과 연결 폴더 줄
  const panels = document.createElement('div'); panels.className = 'skt-panels';
  renderSharingSetup(panels, p, instructions, d.panels.find(panel => panel.groups)?.groups);
  renderSetupSave(panels, p, instructions);
  renderWorktrees(panels, p.worktrees, p.project_dir);
  const opts = document.createElement('div'); opts.className = 'skt-opts';
  if(p.link_dirs){
    // 공유와 그룹이 어느 폴더에 링크를 만드는지. 쓰지 않는 에이전트의 폴더를 여기서 뺀다.
    const box = document.createElement('div'); box.className = 'link-options';
    box.title = t().link_dirs_tip;
    box.appendChild(document.createTextNode(t().link_dirs_label + ' '));
    for(const dir of p.link_dirs){
      const label = document.createElement('label'); label.className = 'lk-opt';
      const cb = document.createElement('input'); cb.type = 'checkbox'; cb.checked = dir.on;
      cb.dataset.skillLink = dir.dir;
      // 마지막 하나는 끌 수 없다. 공유할 곳이 없으면 체크박스가 아무 일도 못 한다.
      cb.disabled = dir.on && p.link_dirs.filter(x => x.on).length === 1;
      cb.onchange = () => {
        cb.blur();
        setLinkDirs(p.link_dirs.filter(x => x.dir === dir.dir ? cb.checked : x.on).map(x => x.dir));
      };
      label.appendChild(cb);
      label.title = dir.dir;
      label.appendChild(document.createTextNode(dir.dir));
      box.appendChild(label);
    }
    opts.appendChild(box);
  }
  if(p.claude_connect){
    // 설치 뒤에 빠진 링크. 저장소에 파일이 말없이 생기지 않도록 누를 때만 만든다.
    const cc = p.claude_connect;
    const box = document.createElement('div'); box.className = 'note skt-connect';
    const line = document.createElement('div');
    line.textContent = cc.group ? t().claude_connect_group(cc.group) : t().claude_connect(cc.names.length);
    box.appendChild(line);
    if(cc.names.length){
      const list = document.createElement('div');
      list.textContent = cc.names.slice(0, 5).join(', ') + (cc.names.length > 5 ? ' ' + t().group_more(cc.names.length - 5) : '');
      list.title = cc.names.join(', ');
      box.appendChild(list);
    }
    const actions = document.createElement('div'); actions.style.marginTop = '6px';
    const yes = document.createElement('button'); yes.className = 'btn'; yes.textContent = t().claude_connect_yes;
    yes.onclick = () => connectClaude(false);
    const no = document.createElement('button'); no.className = 'btn'; no.style.marginLeft = '8px'; no.textContent = t().claude_connect_no;
    no.title = t().claude_connect_no_tip;
    no.onclick = () => connectClaude(true);
    actions.appendChild(yes); actions.appendChild(no);
    box.appendChild(actions);
    opts.appendChild(box);
  }
  if(panels.children.length) c.appendChild(panels);
  if(opts.children.length) c.appendChild(opts);

  if(!rows.length){
    const e = document.createElement('div'); e.className = 'empty';
    e.innerHTML = `<span>📦</span><span>${t().no_skills}</span>`;
    c.appendChild(e);
    return;
  }

  // 표: 묶음 행(플러그인 · 개별 스킬 · Codex 플러그인 스킬) 아래에 행을 둔다.
  const box = document.createElement('div'); box.className = 'skt-wrap';
  const table = document.createElement('table'); table.className = 'skt';
  const thead = document.createElement('thead'); const htr = document.createElement('tr');
  for(const [i, text] of [t().col_name, t().col_tokens, t().col_agents, t().col_state, t().share_col].entries()){
    const th = document.createElement('th'); th.scope = 'col'; th.textContent = text;
    if(i === 4) th.appendChild(tipMark(t().share_col_tip, true));
    if(i === 1) th.className = 'skt-tok';
    htr.appendChild(th);
  }
  thead.appendChild(htr); table.appendChild(thead);
  const tbody = document.createElement('tbody');
  const group = (text, tip) => { const tr = sktRow(tbody, 'skt-grp'); const td = sktCell(tr, ''); td.colSpan = 5; td.textContent = text; if(tip) td.appendChild(tipMark(tip, false)); };
  const plugins = rows.filter(r => r.enabled !== null && (skillFilter === 'all' || (r.skills||[]).some(s => keep(r, s))));
  const loose = rows.find(r => r.enabled === null);
  const looseShown = loose ? (loose.skills||[]).filter(s => !s.fixed && keep(loose, s)) : [];
  const fixedShown = loose ? (loose.skills||[]).filter(s => s.fixed && keep(loose, s)) : [];
  if(plugins.length){
    group(t().grp_plugins(plugins.length));
    for(const row of plugins) pluginRowTable(tbody, p, row, (row.skills||[]).filter(s => keep(row, s)));
  }
  if(looseShown.length){
    group(t().grp_loose(looseShown.length));
    for(const s of looseShown) skillRowTable(tbody, p, loose, s, false);
  }
  if(fixedShown.length){
    group(t().grp_codex(fixedShown.length), t().fixed_codex_tip);
    for(const s of fixedShown) skillRowTable(tbody, p, loose, s, false);
  }
  table.appendChild(tbody); box.appendChild(table); c.appendChild(box);
}

// ---- 그룹 탭 (#54): 카드 격자 ----
let saveFormRequest = '';   // 스킬 탭이 저장 폼을 바로 열 프로젝트
// 열려 있는 워크트리 메뉴. 갱신으로 카드를 다시 그려도 열린 채 유지하려고 key를 둔다.
const groupMenu = {key: '', wrap: null, trigger: null, menu: null};
function closeGroupMenu(){
  if(groupMenu.menu) groupMenu.menu.hidden = true;
  if(groupMenu.trigger) groupMenu.trigger.ariaExpanded = 'false';
  groupMenu.key = ''; groupMenu.wrap = groupMenu.trigger = groupMenu.menu = null;
}
function bindGroupMenu(){
  document.addEventListener('click', e => { if(groupMenu.wrap && !groupMenu.wrap.contains(e.target)) closeGroupMenu(); });
  document.addEventListener('keydown', e => {
    if(e.key !== 'Escape' || !groupMenu.wrap) return;
    const trigger = groupMenu.trigger; closeGroupMenu(); trigger.focus();
  });
}
bindGroupMenu();
function gcEl(tag, cls, text){
  const el = document.createElement(tag); if(cls) el.className = cls;
  if(text !== undefined) el.textContent = text;
  return el;
}
// 상태 알약: [문구 키, 색]. 적용 중인 그룹은 가장 급한 상태 하나만 보인다.
function groupPill(g, isNew){
  const st = g.status || {};
  if(g.assigned){
    if(st.instructions === 'conflict') return ['group_instructions_conflict', 'off'];
    if(st.definition === 'stale') return ['group_pill_stale', 'off'];
    if(st.definition === 'unknown') return ['group_definition_unknown', 'off'];
    if(st.instructions === 'pending') return ['group_instructions_pending', 'off'];
    return ['group_applied_here', ''];
  }
  return isNew ? ['setup_saved', 'ok'] : null;
}
function groupWorktreeMenu(p, g, repoCount, worktrees){
  const key = JSON.stringify([p.project_dir, g.name]);
  const wrap = gcEl('span', 'gc-menu-wrap');
  const trigger = gcEl('button', 'gc-b', t().group_worktrees_btn(repoCount));
  trigger.type = 'button'; trigger.ariaHasPopup = 'menu';
  const menu = gcEl('div', 'gc-menu'); menu.role = 'menu';
  const item = (label, name, enabled) => {
    const b = gcEl('button', 'gc-mi', label); b.type = 'button'; b.role = 'menuitem'; b.disabled = !enabled;
    b.onclick = () => {
      closeGroupMenu();
      if(confirm(t().group_repo_confirm(label, g.name))) assignSet(name, trigger, 'repo');
    };
    menu.appendChild(b);
  };
  item(t().group_repo_apply(repoCount), g.name, true);
  item(t().group_repo_clear(repoCount), '', worktrees.task_group === g.name || !!g.assigned);
  trigger.onclick = () => {
    if(groupMenu.key === key){ closeGroupMenu(); return; }
    closeGroupMenu();
    Object.assign(groupMenu, {key, wrap, trigger, menu});
    menu.hidden = false; trigger.ariaExpanded = 'true';
    menu.children[0]?.focus?.();
  };
  const open = groupMenu.key === key;
  if(open) Object.assign(groupMenu, {wrap, trigger, menu});
  menu.hidden = !open; trigger.ariaExpanded = String(open);
  wrap.append(trigger, menu);
  return wrap;
}
function groupMemberRow(p, g, m){
  const row = gcEl('div', 'gc-m');
  const dot = gcEl('span', 'gc-dot ' + (m.on ? 'on' : 'off'));
  dot.title = m.kind === 'plugin' ? t().member_plugin_tip : t().member_skill_tip;
  row.append(dot, gcEl('span', 'gc-mn', m.name), gcEl('span', 'gc-k', m.kind === 'plugin' ? t().kind_plugin : t().kind_skill));
  const right = gcEl('span', 'gc-mr');
  const picked = m.kind === 'skill' && ((p.skill_choices || {})[m.name] || []).find(f => f.source === m.source);
  if(picked){
    right.appendChild(gcEl('span', 'gc-src', picked.label));
    const action = g.setup_actions?.[m.name];
    if(action?.kind === 'compare' && !Object.values(g.disk_outcome || {}).some(check => check.missing.includes(m.name))){
      const compare = setupActionButton(p.project_dir, g.name, m.name, action);
      compare.className = 'gc-b gc-bs'; compare.textContent = t().group_compare_short;
      right.appendChild(compare);
    }
  }
  if(m.mode){
    right.appendChild(segControl([{key: 'always', label: t().on}, {key: 'manual', label: t().manual, cls: 'm'}], m.mode,
      key => editGroup(key, g.name, m.name, m.kind)));
  } else right.appendChild(gcEl('span', 'gc-src', t().on));
  const rm = gcEl('button', 'gc-x', t().remove); rm.type = 'button';
  rm.title = t().remove_tip(m.name, g.name); rm.ariaLabel = rm.title;
  rm.onclick = () => { if(confirm(t().remove_confirm(m.name, g.name))) editGroup('remove', g.name, m.name, m.kind); };
  right.appendChild(rm);
  row.appendChild(right);
  return row;
}
function groupAddSelect(p, g){
  const sel = gcEl('select', 'gc-add');
  sel.appendChild(gcEl('option', '', t().add_member_ph)).value = '';
  const mk = (label, items, kind) => {
    const grp = document.createElement('optgroup'); grp.label = label;
    for(const it of items){
      if(g.members.some(m => m.name === it && m.kind === kind)) continue;
      // 이름이 같고 내용이 다른 스킬은 파일별로 고른다
      const files = kind === 'skill' && (p.skill_choices || {})[it];
      for(const file of files || [null]){
        const o = document.createElement('option'); o.value = kind + ':' + it;
        o.textContent = file ? `${it} (${file.label})` : it;
        if(file) o.dataset.source = file.source;
        grp.appendChild(o);
      }
    }
    if(grp.children.length) sel.appendChild(grp);
  };
  mk(t().kind_plugin, p.all_plugins || [], 'plugin');
  mk(t().kind_skill, p.all_skills || [], 'skill');
  sel.onchange = () => {
    if(!sel.value) return;
    const [kind, ...rest] = sel.value.split(':');
    sel.blur();  // 포커스가 남아 있으면 render가 갱신을 건너뛰어, 추가한 줄이 안 보인다
    editGroup('add', g.name, rest.join(':'), kind, sel.selectedOptions[0].dataset.source);
  };
  return sel;
}
function renderGroupCard(p, g, newGroup, repoCount, worktrees){
  const card = gcEl('section', 'gc' + (g.assigned ? ' cur' : '')); card.ariaLabel = g.name;
  const plugins = g.members.filter(m => m.kind === 'plugin');
  const skills = g.members.filter(m => m.kind === 'skill');
  const head = gcEl('div', 'gc-h');
  head.appendChild(gcEl('h3', '', g.name));
  const pill = groupPill(g, g.name === newGroup);
  if(pill) head.appendChild(gcEl('span', 'gc-pill ' + pill[1], t()[pill[0]]));
  const btns = gcEl('div', 'gc-btns');
  const edit = gcEl('button', 'gc-b', t().group_edit_instructions); edit.type = 'button';
  edit.onclick = () => { if(!card.querySelector('textarea')) appendInstructionEditor(card, g.name, g.instructions); };
  const apply = gcEl('button', 'gc-b' + (g.assigned ? '' : ' p'), g.assigned ? t().set_clear : t().set_apply); apply.type = 'button';
  apply.onclick = () => {
    if(g.assigned){
      if(confirm(t().unassign_confirm(g.name, p.project_dir))) assignSet('', apply);
    } else if(confirm(t().assign_confirm(g.name, p.project_dir, plugins.map(m => m.name).join(', ') || '-', skills.length, !!g.instructions))){
      assignSet(g.name, apply);
    }
  };
  btns.append(edit, apply);
  if(repoCount) btns.appendChild(groupWorktreeMenu(p, g, repoCount, worktrees));
  head.appendChild(btns);
  card.appendChild(head);
  renderGroupOutcome(card, g, p.project_dir);

  const body = gcEl('div', 'gc-body');
  if(!g.members.length) body.appendChild(gcEl('div', 'gc-m gc-empty', t().group_empty_note));
  for(const m of g.members) body.appendChild(groupMemberRow(p, g, m));
  body.appendChild(groupAddSelect(p, g));
  if(g.status?.error) body.appendChild(gcEl('div', 'gc-note', g.status.error));
  const stillVisible = Object.entries(g.still_visible || {});
  if(stillVisible.length){
    const note = gcEl('div', 'gc-note');
    note.appendChild(gcEl('div', '', t().group_still_visible));
    for(const [agent, names] of stillVisible){
      const more = names.length > 5 ? ' ' + t().group_more(names.length - 5) : '';
      const line = gcEl('div', '', `${agent} (${names.length}): ${names.slice(0, 5).join(', ')}${more}`);
      line.title = names.join(', ');
      note.appendChild(line);
    }
    body.appendChild(note);
  }
  card.appendChild(body);
  return card;
}
function renderGroupsTab(c, p, d, sp){
  c.className = 'skills-tab';
  const worktrees = sp.worktrees;
  const repoCount = worktrees?.can_apply ? worktrees.rows.filter(r => r.available).length : 0;
  const instructions = d.panels.find(panel => panel.files);
  // 저장 폼은 스킬 탭에 있다. 그 폼이 그려지는 조건(renderSetupSave)과 같을 때만 단추를 둔다.
  const canSave = !!instructions?.sync_project && (!selectedProject || selectedProject === p.project_dir);
  const goSave = () => { saveFormRequest = p.project_dir; selectTab('Skills (who can see them)'); rerender(); };
  const head = gcEl('div', 'gc-head');
  head.appendChild(gcEl('h1', '', t().title_groups));
  const ctl = gcEl('div', 'gc-ctl');
  if(canSave){
    const save = gcEl('button', 'gc-b gc-lg', t().group_snapshot); save.type = 'button'; save.onclick = goSave;
    ctl.appendChild(save);
  }
  const newBtn = gcEl('button', 'gc-b gc-lg p', t().new_group); newBtn.type = 'button';
  newBtn.title = t().new_group_tip;
  newBtn.onclick = () => {
    const name = prompt(t().new_group_name_prompt);
    if(!name) return;
    if(c.querySelector('textarea')) return;
    const choice = prompt(t().new_group_first_prompt + [...(p.all_plugins || []), ...(p.all_skills || [])].join('\n'));
    if(choice === null) return;
    const first = choice.trim();
    if(!first){
      appendInstructionEditor(c, name.trim(), '');
      return;
    }
    const isPlugin = (p.all_plugins || []).includes(first);
    const files = !isPlugin && (p.skill_choices || {})[first];
    let source;
    if(files){
      const n = prompt(t().new_group_file_prompt + files.map((f, i) => `${i + 1}. ${f.label}`).join('\n'), '1');
      source = files[Number(n) - 1]?.source;
      if(!source) return;
    }
    editGroup('add', name.trim(), first, isPlugin ? 'plugin' : 'skill', source);
  };
  ctl.appendChild(newBtn);
  head.appendChild(ctl);
  c.append(head, gcEl('p', 'gc-lead', t().groups_guide));
  if(!p.groups.length) c.appendChild(Object.assign(gcEl('div', 'empty'), {innerHTML: `<span>🗂</span><span>${t().no_groups}</span>`}));
  const grid = gcEl('div', 'gc-grid');
  const newGroup = savedSetup?.project === p.project_dir ? savedSetup.group : null;
  const rank = g => g.assigned ? 0 : g.name === newGroup ? 1 : 2;
  const ordered = [...p.groups].sort((a, b) => rank(a) - rank(b));
  for(const g of ordered) grid.appendChild(renderGroupCard(p, g, newGroup, repoCount, worktrees));
  if(canSave){
    const fresh = gcEl('div', 'gc-new');
    const save = gcEl('button', 'gc-b gc-lg', t().group_save_now); save.type = 'button'; save.onclick = goSave;
    fresh.append(gcEl('span', 'gc-plus', '+'), gcEl('span', '', t().group_save_hint), save);
    grid.appendChild(fresh);
  }
  if(grid.children.length) c.appendChild(grid);
}

function drawPanel(c, p, d, sp, overviewGroups){
    // 패널 제목은 탭이 이미 보여 주므로 본문에는 다시 쓰지 않는다.
    if(p.title === 'Activity') renderOverview(c, p, overviewGroups, overviewModel(d, p, overviewGroups, sp));
    else if(p.title === 'Groups') renderGroupsTab(c, p, d, sp);
    else if(p.title === 'Worktrees') renderWorktreeBoard(c, p);
    else if(p.files){
      renderInstructionsTab(c, p);
    } else {
      renderSkillsTab(c, p, d);
    }
}
// ---- 지침 탭 (#53): 파일 표 ----
// 필터는 저장하지 않는다. 펼침(관련 문서·만드는 방법)은 갱신 뒤에도 남는다.
let insFilter = 'all';
const insRelOpen = {};
const INS_CHIPS = ['all', 'global', 'project', 'none'];
const INS_MAIN = ['Claude Code', 'Codex', 'Cursor'];
const INS_REL_FOLD = 3;   // 관련 문서가 이보다 많으면 한 줄로 접는다
const insSize = n => n >= 1024 ? (n / 1024).toFixed(1) + 'KB' : n + 'B';
// 도구 이름표("Codex · Cursor · Zed +", "Codex (replaces AGENTS.md)")를 에이전트 이름 목록으로
const insTools = tool => (tool || '').replace(/ \(.*\)$/, '').replace(/ \+$/, '').split(' · ').filter(Boolean).map(shortAgent);
function insDot(cls, label, title){
  const el = document.createElement('span'); el.className = 'ins-st ' + cls;
  el.appendChild(document.createElement('i'));
  if(label) el.appendChild(document.createTextNode(label));
  if(title) el.title = title;
  return el;
}
function renderInstructionsTab(c, p){
  c.className = 'skills-tab';
  const files = p.files || [], agents = p.agents || [];
  const base = q => q.split('/').pop();
  const home = q => q.replace(/^\/Users\/[^/]+|^\/home\/[^/]+/, '~');
  const inProject = q => q.startsWith(p.project_dir + '/') ? q.slice(p.project_dir.length + 1) : home(q);   // 관련 문서는 프로젝트 안이면 상대 경로로
  // 같은 내용을 읽는 파일은 원본 아래에 들여 쓴다(가리키는 파일이 대상 아래로 간다).
  const byPath = new Map(files.map(f => [f.path, f]));
  const targetsOf = f => !f.link ? [] : f.link.kind === 'symlink' ? [f.link.target] : f.link.targets.map(x => x.path);
  const children = new Map();
  for(const f of files) for(const tp of targetsOf(f)) if(byPath.has(tp)) (children.get(tp) || children.set(tp, []).get(tp)).push(f);
  const nested = new Set([...children.values()].flat().map(f => f.path));
  // 읽는 에이전트: 파일 자신의 도구 + 이 파일을 가리키는 파일을 읽는 에이전트
  const readersOf = (f, seen = new Set()) => {
    if(seen.has(f.path)) return [];
    seen.add(f.path);
    const out = insTools(f.tool);
    for(const r of children.get(f.path) || []) for(const a of readersOf(r, seen)) if(!out.includes(a)) out.push(a);
    return out;
  };
  const counts = {all: files.length, global: 0, project: 0, none: 0};
  for(const f of files){ counts[f.scope]++; if(!f.exists) counts.none++; }

  const head = document.createElement('div'); head.className = 'skills-head';
  const h1 = document.createElement('h1'); h1.textContent = t().title_instructions;
  const sub = document.createElement('span'); sub.className = 'ins-sub'; sub.textContent = t().ins_sub;
  h1.appendChild(sub); head.appendChild(h1);
  const chips = document.createElement('div'); chips.className = 'skt-chips';
  for(const k of INS_CHIPS){
    const chip = document.createElement('button'); chip.className = 'skt-chip' + (insFilter === k ? ' is-on' : '');
    chip.textContent = (k === 'all' ? t().chip_all : k === 'global' ? t().scope_global : k === 'project' ? t().scope_project : t().ins_none) + ' ';
    const n = document.createElement('b'); n.textContent = counts[k]; chip.appendChild(n);
    chip.onclick = () => { insFilter = k; redraw(); };
    chips.appendChild(chip);
  }
  head.appendChild(chips);
  c.appendChild(head);
  const redraw = () => { polling = true; if(lastState) paintBody(lastState); };

  const tip = document.createElement('div'); tip.className = 'ins-tip';
  const label = document.createElement('b'); label.textContent = t().ins_order_label;
  const body = document.createElement('span'); body.className = 'ins-body'; body.textContent = t().ins_order;
  tip.append(label, body);
  if(p.truncated){
    const w = document.createElement('span'); w.className = 'ins-warn'; w.textContent = '⚠ ' + t().scan_truncated;
    tip.appendChild(w);
  }
  c.appendChild(tip);

  const box = document.createElement('div'); box.className = 'skt-wrap';
  const table = document.createElement('table'); table.className = 'skt ins';
  const thead = document.createElement('thead'); const htr = document.createElement('tr');
  for(const [i, text] of [t().ins_col_file, t().col_agents, t().col_state, t().ins_col_size, t().ins_col_mod, ''].entries()){
    const th = document.createElement('th'); th.scope = 'col'; th.textContent = text;
    if(i === 3 || i === 4) th.className = 'ins-r';
    htr.appendChild(th);
  }
  thead.appendChild(htr); table.appendChild(thead);
  const tbody = document.createElement('tbody');
  const COLS = 6;
  const group = (text, extra) => {
    const tr = sktRow(tbody, 'skt-grp'); const td = sktCell(tr, ''); td.colSpan = COLS; td.textContent = text;
    if(extra){ const s = document.createElement('span'); s.className = 'ins-grp-x'; s.textContent = extra; td.appendChild(s); }
  };
  const metaCell = (tr, text) => { const td = sktCell(tr, 'ins-r skt-tok'); td.textContent = text; };
  const iconBtn = (text, label, onclick) => {
    const b = document.createElement('button'); b.className = 'ins-ic'; b.textContent = text;
    b.ariaLabel = label; b.title = label;
    b.onclick = e => { e.stopPropagation(); onclick(); };
    return b;
  };
  const pathCell = (tr, depth) => {
    const td = sktCell(tr, ''); const d = document.createElement('div');
    d.className = 'ins-path' + (depth ? ' sub' : '');
    if(depth){ d.style.paddingLeft = (depth * 22) + 'px'; const l = document.createElement('span'); l.className = 'l'; l.textContent = '└'; d.appendChild(l); }
    td.appendChild(d); return d;
  };
  const readersCell = (tr, names, missing) => {
    const td = sktCell(tr, ''); const ag = document.createElement('div'); ag.className = 'skt-ag';
    for(const a of names) ag.appendChild(agentDot(a, '', ''));
    for(const a of missing) ag.appendChild(agentDot(a, ' no', ''));
    td.appendChild(ag);
  };
  // 내용 미리보기 줄: 행을 누르면 바로 아래에 펼친다
  const previewRow = (tr, path) => {
    const bt = sktRow(tbody, 'ins-box'); const td = sktCell(bt, ''); td.colSpan = COLS;
    const pre = document.createElement('div'); pre.className = 'content'; td.appendChild(pre);
    const toggle = () => showContent(path, pre, null);
    tr.onclick = toggle;
    return toggle;
  };
  const relRow = (doc, depth) => {
    const tr = sktRow(tbody, 'clickable');
    const d = pathCell(tr, depth);
    const nm = document.createElement('span'); nm.textContent = inProject(doc); nm.title = home(doc); d.appendChild(nm);
    const td = sktCell(tr, ''); const dim = document.createElement('span'); dim.className = 'ins-dim';
    dim.textContent = t().related_doc + ' · ' + t().ins_on_call; dim.title = t().related_doc_tip; td.appendChild(dim);
    sktCell(tr, '').appendChild(insDot('ref', t().ins_ref));
    metaCell(tr, '—'); metaCell(tr, '—');
    const toggle = previewRow(tr, doc);
    sktCell(tr, '').appendChild(iconBtn('↗', t().ins_open, toggle));
  };
  const relDocs = (f, depth) => {
    const rel = f.related || [];
    if(!rel.length) return;
    if(rel.length <= INS_REL_FOLD){ for(const doc of rel) relRow(doc, depth); return; }
    const key = JSON.stringify([p.project_dir, f.path]);
    const open = !!insRelOpen[key];
    const tr = sktRow(tbody, 'clickable');
    const d = pathCell(tr, depth);
    if(open) d.appendChild(document.createTextNode(t().ins_rel_all(rel.length)));
    else {
      d.appendChild(document.createTextNode(inProject(rel[0]) + ' '));
      const more = document.createElement('span'); more.className = 'ins-dim'; more.textContent = t().ins_rel_more(rel.length - 1); d.appendChild(more);
    }
    const td = sktCell(tr, ''); const dim = document.createElement('span'); dim.className = 'ins-dim'; dim.textContent = t().ins_on_call; td.appendChild(dim);
    sktCell(tr, '').appendChild(insDot('ref', t().ins_ref));
    metaCell(tr, '—'); metaCell(tr, '—');
    const flip = () => { insRelOpen[key] = !open; redraw(); };
    tr.onclick = flip;
    sktCell(tr, '').appendChild(iconBtn(open ? '▴' : '▾', t().ins_expand, flip));
    if(open) for(const doc of rel) relRow(doc, depth);
  };
  const fileRow = (f, depth) => {
    const tr = sktRow(tbody, f.exists ? 'clickable' : '');
    const d = pathCell(tr, depth);
    d.appendChild(document.createTextNode(home(f.name)));
    if(f.claude_excluded){ const s = document.createElement('span'); s.className = 'tooltag'; s.title = t().claude_excluded_tip; s.textContent = t().claude_excluded; d.appendChild(s); }
    if(f.import_unconfirmed){ const s = document.createElement('span'); s.className = 'tooltag'; s.title = t().import_unconfirmed_tip; s.textContent = t().import_unconfirmed; d.appendChild(s); }
    const names = f.exists ? readersOf(f) : [];
    readersCell(tr, names, f.exists ? INS_MAIN.filter(a => !names.includes(a)) : insTools(f.tool));
    // 상태: 없음(적) / 참조(회: 다른 파일을 가리키거나 Claude Code가 안 읽음) / 읽음(녹)
    const st = sktCell(tr, '');
    if(!f.exists) st.appendChild(insDot('miss', t().ins_none));
    else if(f.link || f.import_unconfirmed || f.claude_excluded){
      const el = insDot('ref', f.link ? '' : t().ins_ref);
      if(f.link){
        const refs = f.link.kind === 'symlink' ? [{text: '→ ' + base(f.link.target), ok: f.link.ok, path: f.link.target}]
                                               : f.link.targets.map(x => ({text: '@' + base(x.path), ok: x.ok, path: x.path}));
        refs.forEach((r, i) => {
          const s = document.createElement('span'); s.className = 'ins-ref'; s.textContent = r.text; s.title = home(r.path);
          if(!r.ok) s.style.textDecoration = 'line-through';
          if(i) el.appendChild(document.createTextNode(' '));
          el.appendChild(s);
        });
      }
      st.appendChild(el);
    } else st.appendChild(insDot('', t().ins_read));
    metaCell(tr, f.exists ? insSize(f.size) : '—');
    metaCell(tr, f.exists ? fmtTime(f.mtime) : '—');
    const act = sktCell(tr, '');
    if(f.exists){
      act.appendChild(iconBtn('↗', t().ins_open, previewRow(tr, f.path)));
    } else {
      const key = 'ins:' + f.path;
      const ht = sktRow(tbody, 'skt-help'); const hd = sktCell(ht, ''); hd.colSpan = COLS;
      const hint = document.createElement('div'); hint.className = 'note help-box';
      hint.textContent = t().ins_howto(home(f.name), insTools(f.tool)[0] || '');
      hd.appendChild(hint);
      const show = () => { ht.style.display = helpOpen[key] ? '' : 'none'; };
      const b = iconBtn('?', t().ins_howto_btn, () => { helpOpen[key] = !helpOpen[key]; b.ariaExpanded = String(!!helpOpen[key]); show(); });
      b.ariaExpanded = String(!!helpOpen[key]);
      show(); act.appendChild(b);
    }
    relDocs(f, depth + 1);
    if(depth < 4) for(const ch of children.get(f.path) || []) fileRow(ch, depth + 1);
  };
  for(const scope of ['global', 'project']){
    if(insFilter !== 'all' && insFilter !== scope && insFilter !== 'none') continue;
    const list = insFilter === 'none' ? files.filter(f => f.scope === scope && !f.exists)
                                      : files.filter(f => f.scope === scope && !nested.has(f.path));
    if(!list.length) continue;
    group(scope === 'global' ? t().scope_global : t().scope_project + ' · ', scope === 'project' && baseName(p.project_dir));
    for(const f of list) fileRow(f, 0);
  }
  if(insFilter === 'all' && agents.length){
    group(t().agents_head + ' · ' + agents.length + ' ', '(.claude/agents)');
    for(const a of agents){
      const tr = sktRow(tbody, 'clickable');
      const td = sktCell(tr, ''); const d = document.createElement('div'); d.className = 'ins-path'; d.textContent = baseName(a.path); d.title = a.name;
      td.appendChild(d);
      if(a.desc){ const s = document.createElement('div'); s.className = 'skt-sub ins-desc'; s.textContent = a.desc; s.title = a.desc; td.appendChild(s); }
      readersCell(tr, ['Claude Code'], INS_MAIN.filter(x => x !== 'Claude Code'));
      sktCell(tr, '').appendChild(insDot('', t().ins_read));
      metaCell(tr, '—'); metaCell(tr, '—');
      sktCell(tr, '').appendChild(iconBtn('↗', t().ins_open, previewRow(tr, a.path)));
    }
  }
  table.appendChild(tbody); box.appendChild(table); c.appendChild(box);
  if(insFilter === 'all' && !agents.length){
    const note = document.createElement('div'); note.className = 'empty';
    note.style.marginTop = '14px';
    note.textContent = t().no_subagents;
    c.appendChild(note);
  }
}

let stateRequest = 0;
let lastStateResponse = 0;
let lastState = null, lastStateUrl = '';
// 탭을 누르면 서버 응답을 기다리지 않고 마지막으로 받은 상태로 본문을 바로 그린다.
function paintBody(d){
  const sp = d.panels.find(p => p.tokens) || {};
  const app = document.getElementById('app');
  // 탭 안의 드롭다운이나 입력 칸을 쓰는 중이면 이번 갱신은 건너뛴다. 다시 그리면 그 요소가
  // 새것으로 바뀌어, 펼쳐 둔 "플러그인 또는 스킬 추가" 목록이 몇 초 만에 닫힌다.
  const busy = document.activeElement;
  const panel = d.panels.find(panel => panel.title === activeTab);
  const project = panel?.project_dir || '';
  const overviewGroups = activeTab === 'Activity'
    ? d.panels.find(p => p.title === 'Groups' && p.project_dir === project) : null;
  const activityState = activeTab === 'Activity'
    ? JSON.stringify([lang, panel, panel && overviewModel(d, panel, overviewGroups, sp), ovEventsOpen, openActivityConnection])
    : activeTab === 'Worktrees'
    ? JSON.stringify([lang, panel, wtbView, wtbRange, wtbFilter, wtbSelected, wtbEndedOpen, wtbIdleOpen, wtbGapsOpen, [...wtbSubOpen], wtbSeen, Math.floor(Date.now() / 60000)]) : '';
  if(activityState && app.dataset.activity === activityState
      && app.dataset.tab === activeTab && app.dataset.project === project) return;
  app.dataset.activity = activityState;
  if(app.dataset.tab === activeTab && app.dataset.project === project
      && (app.querySelector('textarea') || (busy && app.contains(busy) && ['SELECT', 'INPUT'].includes(busy.tagName)))) return;
  // 본문을 비우는 순간 문서 높이가 줄어 화면이 맨 위로 튄다. 같은 탭·프로젝트를 다시 그릴 때만
  // 페이지와 안쪽 가로 스크롤(도식·표) 위치를 기억해 두었다가 되돌린다. 탭·프로젝트가 바뀌면 맨 위에서 시작한다.
  const page = document.scrollingElement, scrollers = ['.wtb-dia', '.skt-wrap'];
  const inner = () => scrollers.map(s => [...(app.querySelectorAll?.(s) || [])]);
  const kept = app.dataset.tab === activeTab && app.dataset.project === project && page
    ? {x: page.scrollLeft, y: page.scrollTop, inner: inner().map(els => els.map(e => e.scrollLeft))} : null;
  app.dataset.tab = activeTab;
  app.dataset.project = project;
  currentProjectDir = project;
  app.innerHTML='';
  for(const p of d.panels){
    if(p.title !== activeTab) continue;
    const c = document.createElement('div'); c.className='card wide';
    drawPanel(c, p, d, sp, overviewGroups);
    app.appendChild(c);
  }
  if(kept){
    inner().forEach((els, i) => els.forEach((e, j) => { if(kept.inner[i][j] != null) e.scrollLeft = kept.inner[i][j]; }));
    page.scrollLeft = kept.x; page.scrollTop = kept.y;
  }
  const pr = d.proc || {};
  document.getElementById('tsText').textContent = t().updated + new Date(d.ts*1000).toLocaleTimeString() +
    (pr.mb ? ` · ${t().usage(pr.mb, pr.cpu)}` : '');
}
// 첫 /api/state 응답이 오기 전까지만 보이는 자리표시. paintBody·renderSidebarList가 비우므로 이후엔 다시 나오지 않는다.
function showLoading(){
  const mk = () => Object.assign(document.createElement('div'), {className: 'dim', textContent: t().loading});
  document.getElementById('app').appendChild(mk());
  document.getElementById('sidebar').querySelector('.sb-list')?.appendChild(mk());
}
async function tick(){
  if(!polling) return;
  const request = ++stateRequest;
  const url = stateUrl();
  const r = await fetch(url); const d = await r.json();
  if(url !== stateUrl() || request < lastStateResponse) return;
  lastStateResponse = request;
  const upd = d.panels.find(p => p.panel === 'update');
  renderUpdate(upd); renderOldService(upd);
  const sp = d.panels.find(p => p.tokens) || {};
  lastTokens = sp.tokens || null; lastLoad = sp.load || null;
  lastInstructions = d.panels.find(p => p.title === 'Instructions & agents (read-only)') || null;
  renderHeadline();
  if(upd) renderFeedback(upd);
  renderSidebar(d.panels.find(p => p.known_projects) || {known_projects: [], project_dir: selectedProject});
  renderTopBar();
  lastState = d; lastStateUrl = url;
  paintBody(d);
  wtbToastApprovals(d);
}

// 갱신 주기는 사용자가 정한다. 3초는 켜두고 보는 화면에는 과할 수 있고,
// 파일을 계속 읽는 일이라 조용히 두고 싶을 때도 있다.
const PERIODS = [1, 3, 10, 30, 60, 0];
let period = +(localStorage.getItem('agent-hud-period') ?? 3);
let timer = null;
function applyPeriod(){
  if(timer) clearInterval(timer);
  timer = period > 0 ? setInterval(tick, period * 1000) : null;
}
function renderPeriod(){
  const sel = document.getElementById('period');
  sel.innerHTML = '';
  for(const p of PERIODS){
    const o = document.createElement('option');
    o.value = p; o.textContent = p ? t().every_n(p) : t().paused;
    if(p === period) o.selected = true;
    sel.appendChild(o);
  }
  sel.title = t().period_tip;
}
document.getElementById('period').onchange = e => {
  period = +e.target.value;
  localStorage.setItem('agent-hud-period', period);
  applyPeriod();
  if(period > 0) tick();
};
renderPeriod();
showLoading(); tick(); applyPeriod();
</script></body></html>"""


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


class Handler(http.server.BaseHTTPRequestHandler):
    _PROJECT_POST = {
        "/api/toggle", "/api/skilltoggle", "/api/activate",
        "/api/claudeconnect", "/api/linkdirs", "/api/linkskill",
    }
    _JSON_POST = _PROJECT_POST | {"/api/worktrees", "/api/group", "/api/register", "/api/unregister"}

    def log_message(self, *a): pass

    def _send_body(self, body, content_type, code=200):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, obj, code=200):
        self._send_body(json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8", code)

    def _api_error(self, message, code=400):
        self._send_json({"ok": False, "error": message}, code)

    def do_GET(self):
        from urllib.parse import urlparse, parse_qs, unquote
        if self.path.startswith("/api/state"):
            qs = parse_qs(urlparse(self.path).query)
            proj = unquote((qs.get("project") or [""])[0]) or None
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
                options = {key: payload[key] for key in ("project_only", "instructions", "selected_skills") if key in payload}
                if ("project_only" in options and not isinstance(options["project_only"], bool)) or (
                        "selected_skills" in options and options.get("project_only") is not True):
                    return self._api_error("bad request")
                ok, err = snapshot_group(payload.get("group", ""), project, **options)
            else:
                ok, err = modify_group(payload.get("action", ""), payload.get("group", ""),
                                       payload.get("member", "") or payload.get("plugin", ""),
                                       payload.get("kind", "plugin"), payload.get("source"))
        elif route == "/api/activate":
            scope = payload.get("scope", "project")
            group = payload.get("group", "")
            if not isinstance(group, str) or scope not in ("project", "repo"):
                return self._api_error("bad request")
            if scope == "repo":
                return self._send_json(assign_set_repo(group, project))
            ok, err = assign_set(group, project)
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
        if args[0] != "save" or len(args) not in (2, 3):
            print(USAGE, file=sys.stderr)
            return 2
        ok, error = snapshot_group(args[1], os.path.abspath(args[2]) if len(args) == 3 else os.getcwd())
        if not ok:
            print(error, file=sys.stderr)
            return 1
        print(f'"{args[1].strip()}" Task Group 저장')
        return 0
    sets = read_sets()
    if not sets:
        print("정의된 Task Group이 없습니다. 대시보드에서 만들 수 있습니다.")
        return 0
    here = os.path.abspath(os.getcwd())
    assigned = read_json(SETS_FILE, {}).get(here, "")
    for name, entry in sets.items():
        mark = " ← 이 폴더에 적용됨" if name == assigned else ""
        print(f"{name}  플러그인 {len(entry['plugins'])} · 스킬 {len(entry['skills'])}{mark}")
    return 0


def cli_apply_repo(group, project_dir):
    result = assign_set_repo(group, os.path.abspath(project_dir))
    if result["ok"]:
        print(f'워크트리 {len(result["results"])}곳에 반영했습니다. 새 세션에서 확인하세요.')
        return 0
    if result["error"]:
        print(result["error"], file=sys.stderr)
    for path, state in result["results"].items():
        if not state["ok"]:
            print(f'{path}: {state["error"]}', file=sys.stderr)
    return 1


def cli_apply(group, project_dir):
    """그룹을 폴더에 적용한다. 서버가 떠 있지 않아도 된다 -- 같은 함수를 직접 부른다."""
    project_dir = os.path.abspath(project_dir)
    if not os.path.isdir(project_dir):
        print(f"폴더가 없습니다: {project_dir}", file=sys.stderr)
        return 1
    if group and group not in read_sets():
        print(f"해당 Task Group이 없습니다: {group}", file=sys.stderr)
        print("agent-hud groups 로 목록을 볼 수 있습니다.", file=sys.stderr)
        return 1
    register_project(project_dir)      # 대시보드 목록에도 올려둔다
    ok, err = assign_set(group, project_dir)
    if not ok:
        print(f"적용하지 못했습니다: {err}", file=sys.stderr)
        return 1
    what = f'"{group}" 적용' if group else "적용 해제"
    print(f"{what} — {project_dir}")
    print("작업 지침과 플러그인 변경은 새 세션에서 확인하세요.")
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
        definition = "current" if record.get("hash") == _group_definition_hash(entry) else "stale"
    return {"project": project, "task_group": assigned, "instructions": instruction_status, "definition": definition,
            "last_apply": "partial" if error else "completed" if assigned and saved else "unknown" if assigned else "off",
            "error": error}


def _mcp_list_task_groups():
    return {"task_groups": [{"name": name, "plugins": len(e["plugins"]), "skills": len(e["skills"]),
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


def _mcp_edit_task_group(name, action, member=None, kind=None, source=None, instructions=None):
    name = name.strip()
    if action == "instructions":
        if instructions is None or any(v is not None for v in (member, kind, source)):
            raise ValueError("Provide instructions only. Use an empty string to clear them.")
        member = instructions
    else:
        if action not in ("add", "remove", "manual", "always"):
            raise ValueError("unknown Task Group edit action")
        if not member or instructions is not None:
            raise ValueError("Provide the exact member name for this edit.")
        if action in ("manual", "always") and kind is None:
            kind = "skill"
        if kind not in ("skill", "plugin"):
            raise ValueError("Specify kind as skill or plugin.")
        if source is not None and (action != "add" or kind != "skill" or not source):
            raise ValueError("Provide a known source path only when adding a skill.")
    with _group_transaction():
        ok, error = _modify_group(action, name, member, kind, source, existing_only=True)
        if not ok:
            raise ValueError(error)
        return _mcp_get_task_group(name)


def _mcp_get_active_task_group(project):
    with _group_transaction():
        return _task_group_status(_registered_task_project(project))


def _mcp_set_active_task_group(project, task_group):
    with _group_transaction():
        project = _registered_task_project(project)
        if task_group == "":
            raise ValueError("Use null to deactivate a Task Group.")
        ok, error = _assign_set("" if task_group is None else task_group, project)
        result = _task_group_status(project)
        return {**result, "ok": ok, "error": error or result["error"],
                "next_session": "Start a new agent session in this project to verify the effective instructions and skills."}


def cli_mcp():
    try:
        from mcp.server.fastmcp import FastMCP
    except ImportError:
        print("Agent HUD MCP requires the optional 'mcp>=1.28,<2' SDK in this Python environment.", file=sys.stderr)
        return 1

    mcp = FastMCP("Agent HUD", instructions="Read and edit Agent HUD Task Group definitions, and apply them to registered projects.")

    @mcp.tool()
    def list_task_groups() -> dict:
        """List the Task Groups configured in Agent HUD."""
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
        action: Literal["instructions", "add", "remove", "manual", "always"],
        member: str | None = None,
        kind: Literal["skill", "plugin"] | None = None,
        source: str | None = None,
        instructions: str | None = None,
    ) -> dict:
        """On user request, edit an existing Task Group definition.

        For instructions, set instructions to Markdown or an empty string to clear it.
        For add or remove, give the exact member name and kind. Adding a skill can pin
        a known source path. Manual and always change the invocation mode of a member skill.
        """
        return _mcp_edit_task_group(name, action, member, kind, source, instructions)

    @mcp.tool()
    def get_active_task_group(project: str) -> dict:
        """Get the recorded Task Group and status for a registered absolute project path."""
        return _mcp_get_active_task_group(project)

    @mcp.tool()
    def set_active_task_group(project: str, task_group: str | None) -> dict:
        """On user request, change a registered absolute project path's Task Group. Pass null to deactivate it."""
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
agent-hud groups               Task Group 목록
agent-hud groups save <이름> [폴더]  현재 스위치를 Task Group으로 저장
agent-hud apply <Task Group> [폴더]  폴더에 적용 (기본은 현재 폴더)
agent-hud apply --off [폴더]    적용 해제
agent-hud apply <이름|--off> --repo [폴더]  같은 저장소의 현재 워크트리에 적용 또는 해제
agent-hud mcp                  선택 설치한 로컬 MCP 서버 실행
agent-hud worktrees [폴더]      같은 저장소의 worktree와 스킬 파일 상태
agent-hud worktrees apply [폴더] 저장된 스킬 구성 추가 (세션 시작 전 선택 사항)
agent-hud tokens setup         스킬 토큰 수를 세는 도구(tiktoken)를 이 도구 폴더 안에 설치
agent-hud activity              프로젝트별 라이브 현황 연결 설정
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
        if rest[1:2] == ["--repo"]:
            if len(rest) > 3:
                print(USAGE, file=sys.stderr)
                sys.exit(2)
            sys.exit(cli_apply_repo(group, rest[2] if len(rest) == 3 else os.getcwd()))
        target = rest[1] if len(rest) > 1 else os.getcwd()
        sys.exit(cli_apply(group, target))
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

    register_project(PROJECT_DIR)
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
