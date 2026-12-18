"""카드의 에이전트별 칸 상태(_group_agent_status)가 실제 디스크 판정과 맞는지 본다. 기대 문구는 사용자가 겪는 결과에서 만든다:
   - 파일이 없어졌으면 「자동 적용」이 아니라 누락, 전역에서 이미 보이면 agy 실행 명령을 요구하지 않는다(agy acp 실측, controls.md A·matrix 3.6)
   - SKILL.md 만 작업 폴더 밖이면 agy 는 읽지 않는다(matrix 3.6 「SKILL.md 만 링크: 안 나옴」)
   - Claude Code 설정을 쓰지 않는 폴더(.claude/skills 관리 제외)는 「자동」이 아니라 관리 제외
   - -c 는 사용자의 기존 규칙에 합쳐지고 가장 우선한다(codex-cli 0.177.4, controls.md C4-C8)라서 명령에는 끌 스킬만 적는다
   python3 tests/test_agent_cells.py"""
import importlib.util, json, os, shlex, shutil, tempfile
from pathlib import Path
from test_worktrees import repo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("hud", os.path.join(ROOT, "server.py"))
hud = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hud)


def skill(root, name):
    os.makedirs(os.path.join(root, name), exist_ok=True)
    with open(os.path.join(root, name, "SKILL.md"), "w") as f:
        f.write(f"---\nname: {name}\ndescription: test\n---\nbody\n")
    return os.path.realpath(os.path.join(root, name))


def status(proj):
    return hud._agent_status_here(proj)


def main():
    tmp = os.path.realpath(tempfile.mkdtemp())
    try:
        os.environ.pop("CODEX_HOME", None)
        home = os.path.join(tmp, "home"); proj = str(repo(Path(tmp) / "proj"))
        os.makedirs(os.path.join(home, ".claude"))
        hud.HOME, hud.CLAUDE_DIR = home, os.path.join(home, ".claude")
        hud.MODES_FILE, hud.SETS_FILE = os.path.join(tmp, "modes.json"), os.path.join(tmp, "sets.json")
        hud.PROJECTS_FILE, hud.LINK_DIRS_FILE = os.path.join(tmp, "projects.json"), os.path.join(tmp, "link-dirs.json")
        hud._codex_config = lambda: {}
        hud.known_projects = lambda: [proj]
        hud.PROJECT_DIR = proj
        source = skill(os.path.join(home, ".claude", "skills"), "s")      # 그룹 원본: 프로젝트 밖
        json.dump({"g": {"plugins": [], "skills": ["s"], "sources": {"s": source}}}, open(hud.MODES_FILE, "w"))
        ok, err = hud.assign_set("g", proj)
        assert ok, err

        # 프로젝트 밖을 가리키는 링크: agy 는 실행 명령이 필요하고, 그 명령은 대상의 부모 폴더를 준다. Codex·Claude 는 자동.
        st = status(proj)
        # B2 단계 6: 플러그인은 그룹 스킬 수의 분모에 넣지 않는다.
        json.dump({"g": {"plugins": ["missing@market"], "skills": ["s"], "sources": {"s": source}}}, open(hud.MODES_FILE, "w"))
        check = hud._group_disk_outcome(proj, "g", hud.collect_skills({"project_dir": proj})["rows"])["Claude Code"]
        assert check["expected"] == 2 and check["skills_expected"] == 1 and check["skills_found"] == 1, check
        json.dump({"g": {"plugins": [], "skills": ["s"], "sources": {"s": source}}}, open(hud.MODES_FILE, "w"))
        assert st["cells"]["Antigravity"]["visible"] == "cmd" and st["cells"]["Codex"]["visible"] == "auto", st["cells"]
        assert st["cells"]["Claude Code"] == {"visible": "auto", "exclude": "auto", "manual": "none", "plugin": "none"}, st["cells"]
        assert st["agy_command"] == f"cd {shlex.quote(proj)} && agy --add-dir {shlex.quote(os.path.dirname(source))}", st["agy_command"]
        assert all(st["cells"][a]["manual"] == "unsupported" for a in ("Codex", "Antigravity"))
        # design-A §1: a group with no Codex/agy plugin selection does not manage them.
        assert st["cells"]["Codex"]["plugin"] == "unmanaged" and st["cells"]["Antigravity"]["plugin"] == "unmanaged"
        assert st["cells"]["Antigravity"]["exclude"] == "none" and st["cells"]["Codex"]["exclude"] == "none"

        # 카드·CLI(apply·groups)·MCP(get·set)가 같은 값을 쓴다: 같은 폴더의 같은 명령을 어디서든 얻는다
        import contextlib, io
        def printed(fn, *args):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                fn(*args)
            return out.getvalue()
        assert st["agy_command"] in printed(hud.cli_apply, "g", proj), "apply 가 agy 명령을 안 보인다"
        os.chdir(proj)
        assert st["agy_command"] in printed(hud.cli_groups), "groups 가 agy 명령을 안 보인다"
        assert hud.AGY_BASIS in printed(hud.cli_groups), "agy 명령에 근거 범위(agy acp 실측·대화형 미확인)를 적지 않았다"
        assert st["agy_command"] in printed(hud.cli_apply_repo, "g", proj), "apply --repo 가 체크아웃별 agy 명령을 안 보인다"
        mcp_status = hud._mcp_get_active_task_group(proj)
        assert mcp_status["agent_commands"] == {"Antigravity": st["agy_command"]}
        assert mcp_status["agent_cells"] == st["cells"] and mcp_status["agy_versions"] == hud.AGY_VERSIONS
        assert "그룹 밖 스킬 숨김 대상 없음" in printed(hud.cli_groups)
        assert hud._mcp_set_active_task_group(proj, "g")["agent_commands"] == {"Antigravity": st["agy_command"]}
        card = hud.build_state(proj)
        group = next(g for p in card["panels"] if "groups" in p for g in p["groups"] if g["assigned"])
        assert group["agy_command"] == st["agy_command"] and group["cells"] == st["cells"], "카드가 다른 값을 쓴다"

        # 같은 원본이 전역 ~/.agents/skills 에서 이미 보이면 agy 에 명령을 요구하지 않는다. 프로젝트 링크가 없어도 누락이 아니다.
        os.symlink(source, os.path.join(home, ".agents", "skills", "s")) if os.makedirs(os.path.join(home, ".agents", "skills")) is None else None
        st = status(proj)
        assert st["cells"]["Antigravity"]["visible"] == "auto" and not st["agy_command"], st["cells"]["Antigravity"]
        os.unlink(os.path.join(proj, ".agents", "skills", "s"))
        assert status(proj)["cells"]["Antigravity"]["visible"] == "auto", "전역에서 보이는데 누락으로 셌다"
        os.unlink(os.path.join(home, ".agents", "skills", "s"))

        # 링크가 없어졌고 전역에도 없으면 「자동 적용」이 아니라 누락, Codex 도 마찬가지
        st = status(proj)
        assert st["cells"]["Antigravity"]["visible"] == "missing" and st["cells"]["Codex"]["visible"] == "missing", st["cells"]
        assert not st["agy_command"]
        hud.assign_set("g", proj)

        # 폴더는 프로젝트 안, SKILL.md 만 밖: agy 는 읽지 않는다(누락으로 셈, 추가 폴더 명령도 주지 않는다)
        agy_dir = os.path.join(proj, ".agents", "skills", "s")
        os.unlink(agy_dir)
        os.makedirs(agy_dir)
        os.symlink(os.path.join(source, "SKILL.md"), os.path.join(agy_dir, "SKILL.md"))
        index = hud._skill_root_index(proj)
        assert "Antigravity" not in index["s"]["agents"], "SKILL.md 만 밖을 가리키는 스킬을 agy 가 읽는다고 셌다"
        hud.assign_set("g", proj)
        shutil.rmtree(agy_dir, ignore_errors=True)
        hud.assign_set("g", proj)

        # 심볼릭 링크 뒤의 ".." : 원본의 실제 위치가 local_path 와 realpath 에서 달라도 프로젝트 링크를 같은 원본으로 본다
        shared = os.path.join(tmp, "shared"); os.makedirs(os.path.join(shared, "child"))
        os.symlink(os.path.join(shared, "child"), os.path.join(tmp, "hop"))
        real_s = skill(shared, "dotdot")                       # 실제 위치(realpath)
        skill(tmp, "dotdot")                                   # ".." 를 먼저 접으면 닿는 가짜 위치
        linked_source = os.path.join(home, ".claude", "skills", "dotdot")
        os.symlink(os.path.join(tmp, "hop", "..", "dotdot"), linked_source)
        assert os.path.realpath(linked_source) == real_s
        json.dump({"g": {"plugins": [], "skills": ["dotdot"], "sources": {"dotdot": linked_source}}}, open(hud.MODES_FILE, "w"))
        hud.assign_set("g", proj)
        cells = status(proj)["cells"]
        assert cells["Codex"]["visible"] == "auto" and cells["Antigravity"]["visible"] == "cmd", cells
        json.dump({"g": {"plugins": [], "skills": ["s"], "sources": {"s": source}}}, open(hud.MODES_FILE, "w"))
        hud.assign_set("g", proj)

        # Codex: 그룹 밖 스킬을 이미 사용자 설정이 껐으면 「이미 충족」, 대상이 없으면 「대상 없음」, 끌 게 있으면 명령에 그 스킬만 적는다
        other = skill(os.path.join(home, ".agents", "skills"), "other")
        hud._codex_config = lambda: {"skills": {"config": [{"path": os.path.join(other, "SKILL.md"), "enabled": False}]}}
        st = status(proj)
        assert st["cells"]["Codex"]["exclude"] == "done" and not st["codex_command"], st["cells"]["Codex"]
        hud._codex_config = lambda: {}
        st = status(proj)
        assert st["cells"]["Codex"]["exclude"] == "cmd", st["cells"]["Codex"]
        value = shlex.split(st["codex_command"])[-1]
        assert value.count("enabled=") == 1 and "other" in value, value
        hud._codex_config = lambda: {"skills": {"config": [{"path": os.path.join(other, "SKILL.md"), "enabled": False},
                                                          {"name": "keep", "enabled": True}]}}
        os.makedirs(os.path.join(home, ".agents", "skills", "second"))
        skill(os.path.join(home, ".agents", "skills"), "second")
        cmd = shlex.split(hud._agent_status_here(proj)["codex_command"])[-1]
        assert "keep" not in cmd and cmd.count("enabled=") == 1 and "second" in cmd, f"사용자 기존 규칙을 다시 실었다: {cmd}"
        shutil.rmtree(os.path.join(home, ".agents"))
        hud._codex_config = lambda: {}
        assert status(proj)["cells"]["Codex"]["exclude"] == "none"

        # Claude Code 설정을 쓰지 않는 폴더(.claude/skills 관리 제외)는 「자동」이 아니라 관리 제외
        hud.set_link_dirs(proj, [".agents/skills"])
        cc = status(proj)["cells"]["Claude Code"]
        assert set(cc.values()) == {"unmanaged"} or cc["manual"] == "unmanaged", cc
        assert all(v in ("unmanaged",) for k, v in cc.items() if k != "manual")
        hud.set_link_dirs(proj, [".claude/skills", ".agents/skills"])

        # 저장한 정의가 마지막 적용과 달라졌으면(스킬을 뺐다) 칸을 믿게 하지 않고, 복사할 명령도 주지 않는다
        json.dump({"g": {"plugins": [], "skills": [], "sources": {}}}, open(hud.MODES_FILE, "w"))
        st = status(proj)
        assert st["cells"]["Codex"]["visible"] == "stale" and st["cells"]["Codex"]["manual"] == "unsupported", st["cells"]
        assert not st["codex_command"] and not st["agy_command"]
        print("PASS")
    finally:
        shutil.rmtree(tmp)


if __name__ == "__main__":
    main()
