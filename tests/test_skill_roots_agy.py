"""Antigravity CLI(agy)가 읽는 스킬 폴더를 뱃지에 반영하는지 본다. 2026-09 센티널 실측(ADR 10):
   - 전역 ~/.gemini/config/skills 를 읽는다
   - 프로젝트 .agents/skills 를 읽는다(링크도 따라간다)
   - 전역 ~/.agents/skills 는 읽지 않았다(2026-09). agy 1.5.32 에서는 읽는다(2026-12-17 실측, 추가 확인은 ACP 로 함)
   python3 tests/test_skill_roots_agy.py"""
import importlib.util, os, shutil, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("hud", os.path.join(ROOT, "server.py"))
hud = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hud)

AGY = "Antigravity"


def skill(root, name):
    os.makedirs(os.path.join(root, name))
    with open(os.path.join(root, name, "SKILL.md"), "w") as f:
        f.write(f"---\nname: {name}\ndescription: test\n---\nbody\n")


def main():
    tmp = tempfile.mkdtemp()
    try:
        home = os.path.join(tmp, "home"); proj = os.path.join(tmp, "proj")
        skill(os.path.join(home, ".gemini", "config", "skills"), "agy-global")
        skill(os.path.join(home, ".agents", "skills"), "agents-global")
        skill(os.path.join(proj, ".agents", "skills"), "agents-project")
        hud.HOME = home

        assert AGY in hud.SKILL_AGENTS, "Antigravity가 에이전트 목록에 없다"
        index = hud._skill_root_index(proj)
        assert index["agy-global"]["agents"] == [AGY], index["agy-global"]
        assert AGY in index["agents-project"]["agents"], "프로젝트 .agents/skills를 agy가 읽는데 표시하지 않는다"
        assert AGY in index["agents-global"]["agents"], "agy 1.5.32는 ~/.agents/skills를 읽는다(실측)"

        # 원본 위치로도 잡혀서 그룹 링크의 원본이 될 수 있다
        assert "agy-global" in hud.skill_sources(proj), "~/.gemini/config/skills를 링크 원본으로 못 찾는다"

        # 프로젝트 .agents/skills 의 링크는 대상이 작업 폴더 밖이면 agy 가 읽지 않는다(agy 1.5.32 ACP 실측)
        skill(os.path.join(tmp, "lib"), "linked-out"); skill(os.path.join(proj, ".agent-hud", "skills"), "linked-in")
        os.symlink(os.path.join(tmp, "lib", "linked-out"), os.path.join(proj, ".agents", "skills", "linked-out"))
        os.symlink(os.path.join(proj, ".agent-hud", "skills", "linked-in"), os.path.join(proj, ".agents", "skills", "linked-in"))
        index = hud._skill_root_index(proj)
        assert AGY not in index["linked-out"]["agents"] and "Codex" in index["linked-out"]["agents"], index["linked-out"]
        assert AGY in index["linked-in"]["agents"], index["linked-in"]
        # 밖을 가리키는 그룹 링크가 있으면 agy 를 --add-dir 로 띄우는 명령을 만든다(복사용)
        rows = []   # 전역에서 이미 보이는 같은 원본을 거르는 경우는 test_agent_cells 에서 본다
        missing, outside = hud._agy_links(proj, {"linked-out": os.path.realpath(os.path.join(tmp, "lib", "linked-out")),
                                                 "linked-in": os.path.realpath(os.path.join(proj, ".agent-hud", "skills", "linked-in")),
                                                 "nothing": "/x"}, rows)
        assert missing == ["nothing"] and outside == {"linked-out": os.path.realpath(os.path.join(tmp, "lib"))}, (missing, outside)
        assert hud._agy_command(proj, [os.path.realpath(os.path.join(tmp, "lib")), "/a b"]).endswith(
            f"agy --add-dir {os.path.realpath(os.path.join(tmp, 'lib'))} --add-dir '/a b'")
        assert hud._agy_command(proj, []) == ""
        print("PASS")
    finally:
        shutil.rmtree(tmp)


if __name__ == "__main__":
    main()
