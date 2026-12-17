"""세트가 옛 modes.json을 그대로 읽는지, 프로젝트에 적용할 때 이 세트 스킬만 남기는지,
   그리고 어느 세트에도 없는 링크(사용자가 직접 건 것)는 건드리지 않는지 본다.
   python3 tests/test_sets.py"""
import importlib.util, json, os, shutil, subprocess, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("hud", os.path.join(ROOT, "server.py"))
hud = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hud)


def make_skill(root, name):
    d = os.path.join(root, name)
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, "SKILL.md"), "w").write(f"---\nname: {name}\ndescription: x\n---\n")
    return d


def main():
    tmp = tempfile.mkdtemp()
    try:
        home_skills = os.path.join(tmp, "home", ".agents", "skills")
        for n in ("vid-a", "dev-a", "loose-a"):
            make_skill(home_skills, n)
        hud.HOME = os.path.join(tmp, "home")
        hud.plugin_skills = lambda: {}
        hud.known_plugin_names = lambda: set()
        hud.toggle_plugin = lambda name, on: (True, "")
        hud.MODES_FILE = os.path.join(tmp, "modes.json")
        hud.SETS_FILE = os.path.join(tmp, "sets.json")
        proj = os.path.join(tmp, "proj"); os.makedirs(proj)

        # 옛 형식({이름: [플러그인]})도 읽혀야 한다
        json.dump({"legacy": ["p@m"]}, open(hud.MODES_FILE, "w"))
        assert hud.read_sets() == {"legacy": {"plugins": ["p@m"], "skills": []}}, hud.read_sets()

        json.dump({"video": {"plugins": [], "skills": ["vid-a"]},
                   "dev": {"plugins": [], "skills": ["dev-a"]}}, open(hud.MODES_FILE, "w"))

        # 사용자가 직접 건 링크 -- 어느 세트에도 없다
        hud.link_skill("loose-a", True, proj)
        assert hud.skill_is_shared(proj, "loose-a")

        ok, err = hud.assign_set("video", proj)
        assert ok, err
        assert hud.skill_is_shared(proj, "vid-a"), "세트 스킬이 안 걸렸다"
        assert not hud.skill_is_shared(proj, "dev-a"), "다른 세트 스킬이 걸렸다"
        assert hud.skill_is_shared(proj, "loose-a"), "세트 밖 링크를 건드렸다"
        assert json.load(open(hud.SETS_FILE))[proj] == "video"

        ok, err = hud.assign_set("dev", proj)
        assert ok, err
        assert hud.skill_is_shared(proj, "dev-a") and not hud.skill_is_shared(proj, "vid-a"), "세트 전환이 안 됐다"
        assert hud.skill_is_shared(proj, "loose-a"), "세트 밖 링크를 건드렸다"

        ok, err = hud.assign_set("", proj)
        assert ok, err
        assert not hud.skill_is_shared(proj, "dev-a"), "배정 해제가 안 됐다"
        assert hud.skill_is_shared(proj, "loose-a"), "해제가 세트 밖 링크까지 지웠다"
        assert proj not in json.load(open(hud.SETS_FILE))

        # 세트 편집
        ok, err = hud.modify_group("add", "video", "dev-a", "skill"); assert ok, err
        assert "dev-a" in hud.read_sets()["video"]["skills"]
        ok, err = hud.modify_group("remove", "video", "dev-a", "skill"); assert ok, err
        assert "dev-a" not in hud.read_sets()["video"]["skills"]
        ok, err = hud.modify_group("add", "video", "nope", "skill")
        assert not ok, "모르는 스킬을 그냥 넣었다"
        hud.CLAUDE_DIR = os.path.join(hud.HOME, ".claude")
        os.makedirs(hud.CLAUDE_DIR)
        ok, err = hud.modify_group("manual", "dev", "dev-a", "skill"); assert ok, err
        assert hud.read_sets()["dev"]["manual"] == ["dev-a"]
        ok, err = hud.assign_set("dev", proj); assert ok, err
        assert hud.skill_overrides(proj)[0]["dev-a"] == "user-invocable-only"
        assert os.path.islink(os.path.join(proj, ".agents", "skills", "dev-a"))
        ok, err = hud.assign_set("", proj); assert ok, err
        assert "dev-a" not in hud.skill_overrides(proj)[0]
        ok, err = hud.modify_group("always", "dev", "dev-a", "skill"); assert ok, err
        assert "manual" not in hud.read_sets()["dev"]
        ok, err = hud.modify_group("manual", "dev", "dev-a", "skill"); assert ok, err
        # 제외: 정의에는 남고, 적용하면 그룹에 없는 것과 같다(링크 정리, 스킬·플러그인 끔)
        make_skill(os.path.join(hud.CLAUDE_DIR, "skills"), "own")   # Claude가 직접 읽는 스킬
        ok, err = hud.modify_group("add", "dev", "own", "skill"); assert ok, err
        plain = hud._group_definition_hash(hud.read_sets()["dev"])
        without_own = hud._group_definition_hash({"plugins": [], "skills": ["dev-a"]})
        hud.known_plugin_names = lambda: {"p@m"}
        ok, err = hud.modify_group("add", "dev", "p@m"); assert ok, err
        ok, err = hud.assign_set("dev", proj); assert ok, err
        link = os.path.join(proj, ".agents", "skills", "dev-a")
        local = os.path.join(proj, ".claude", "settings.local.json")
        assert os.path.islink(link) and json.load(open(local))["enabledPlugins"]["p@m"] is True
        for member, kind in (("dev-a", "skill"), ("own", "skill"), ("p@m", "plugin")):
            ok, err = hud.modify_group("exclude", "dev", member, kind); assert ok, err
        entry = hud.read_sets()["dev"]
        assert sorted(entry["excluded"]) == ["dev-a", "own", "p@m"] and "manual" not in entry, entry
        assert entry["skills"] == ["dev-a", "own"] and entry["plugins"] == ["p@m"], entry
        assert hud._mcp_list_task_groups()["task_groups"][1]["skills"] == 0
        ok, err = hud.assign_set("dev", proj); assert ok, err
        assert not os.path.lexists(link), "제외한 스킬 링크가 남았다"
        assert hud.skill_overrides(proj)[0]["own"] == "off"
        assert json.load(open(local))["enabledPlugins"]["p@m"] is False
        for member, kind in (("dev-a", "skill"), ("own", "skill"), ("p@m", "plugin")):
            ok, err = hud.modify_group("always", "dev", member, kind); assert ok, err
        assert "excluded" not in hud.read_sets()["dev"]
        ok, err = hud.assign_set("dev", proj); assert ok, err
        assert os.path.islink(link) and "own" not in hud.skill_overrides(proj)[0]
        assert json.load(open(local))["enabledPlugins"]["p@m"] is True
        ok, err = hud.assign_set("", proj); assert ok, err
        ok, err = hud.modify_group("remove", "dev", "p@m"); assert ok, err
        ok, err = hud.modify_group("remove", "dev", "own", "skill"); assert ok, err
        assert hud._group_definition_hash(hud.read_sets()["dev"]) == without_own
        # excluded 가 비면 해시는 이 기능이 생기기 전 값 그대로다(이미 적용한 그룹이 stale 로 바뀌지 않는다)
        assert hud._group_definition_hash({"plugins": [], "skills": ["dev-a", "own"], "excluded": []}) == \
            "8a6e46ec0cad9ae04d43f349bc3bb1c454326ff341f4ec560873d9ac80a4e6c9"
        ok, err = hud.modify_group("remove", "dev", "dev-a", "skill"); assert ok, err
        assert "dev" not in hud.read_sets()
        print("PASS")
    finally:
        shutil.rmtree(tmp)


def check_plugin_skills():
    """플러그인 속 스킬별 설정: 적용 뒤 settings.local.json, 프로젝트 링크, git info/exclude를 본다."""
    fresh = importlib.util.spec_from_file_location("hud_plugins", os.path.join(ROOT, "server.py"))
    hud = importlib.util.module_from_spec(fresh)
    fresh.loader.exec_module(hud)
    tmp = os.path.realpath(tempfile.mkdtemp())
    try:
        hud.HOME = os.path.join(tmp, "home")
        hud.CLAUDE_DIR = os.path.join(hud.HOME, ".claude")
        hud.MANAGED_SETTINGS = os.path.join(tmp, "managed.json")
        hud.MODES_FILE = os.path.join(tmp, "modes.json")
        hud.SETS_FILE = os.path.join(tmp, "sets.json")
        hud.PROJECTS_FILE = os.path.join(tmp, "projects.json")
        hud.LINK_DIRS_FILE = os.path.join(tmp, "link-dirs.json")
        hud._codex_config = lambda: {}
        cache = os.path.join(hud.CLAUDE_DIR, "plugins", "cache")

        def install(version="1"):
            plugins = {}
            for plugin, skills in (("p@m", ("s", "t", "dmi")), ("q@m", ("s",))):
                root = os.path.join(cache, plugin, version)
                for name in skills:
                    folder = make_skill(os.path.join(root, "skills"), name)
                    open(os.path.join(folder, "SKILL.md"), "a").write(plugin + "\n")   # 플러그인마다 다른 내용
                    if name == "dmi":
                        open(os.path.join(folder, "SKILL.md"), "w").write(
                            "---\nname: dmi\ndisable-model-invocation: true\n---\n")
                plugins[plugin] = [{"installPath": root}]
            os.makedirs(os.path.join(root, "hooks"), exist_ok=True)
            json.dump({"plugins": plugins}, open(os.path.join(hud.CLAUDE_DIR, "plugins", "installed_plugins.json"), "w"))

        install()
        proj = os.path.join(tmp, "repo")
        os.makedirs(proj)
        git = lambda *args: subprocess.run(["git", "-C", proj, "-c", "user.name=t", "-c", "user.email=t@t", *args],
                                           check=True, stdout=subprocess.DEVNULL)
        git("init", "-q")
        git("commit", "-q", "--allow-empty", "-m", "start")
        other = os.path.join(tmp, "other")
        git("worktree", "add", "-q", "--detach", other)
        exclude = os.path.join(proj, ".git", "info", "exclude")
        os.makedirs(os.path.dirname(exclude), exist_ok=True)
        open(exclude, "w").write("mine\n")
        os.makedirs(os.path.join(proj, ".claude"))
        local = os.path.join(proj, ".claude", "settings.local.json")
        json.dump({"enabledPlugins": {"q@m": True}}, open(local, "w"))

        link = lambda name, folder=".claude", at=proj: os.path.join(at, folder, "skills", name)
        linked = lambda at=proj: sorted(n for n in ("s", "t", "dmi") if os.path.islink(link(n, at=at)))
        switches = lambda: json.load(open(local))
        lines = lambda: [l for l in open(exclude).read().splitlines() if l.startswith("/")]
        overrides = lambda: hud.skill_overrides(proj)[0]

        def edit(action, member, kind="skill", group="g", **kw):
            ok, err = hud.modify_group(action, group, member, kind, **kw)
            assert ok, (action, member, err)

        def apply(group="g", at=proj):
            ok, err = hud.assign_set(group, at)
            assert ok, err

        def card(group="g"):
            found = [x for x in hud.collect_groups({"project_dir": proj})["groups"] if x["name"] == group][0]
            return {m["name"]: m for m in found["members"]}

        def missing():
            rows = hud.collect_skills({"project_dir": proj})["rows"]
            return hud._group_disk_outcome(proj, "g", rows)

        # 설정이 없으면 지금과 같다: 플러그인을 켜고 링크를 만들지 않는다
        edit("add", "p@m", "plugin")
        plain = hud._group_definition_hash(hud.read_sets()["g"])
        apply()
        assert switches()["enabledPlugins"] == {"p@m": True, "q@m": False} and not linked() and not lines()

        # s 이름 칠 때만: 플러그인을 끄고 모든 스킬을 .claude/skills에만 걸며, s만 목록에서 뺀다
        edit("manual", "s", plugin="p@m")
        assert hud._group_definition_hash(hud.read_sets()["g"]) != plain
        apply()
        assert switches()["enabledPlugins"]["p@m"] is False and linked() == ["dmi", "s", "t"]
        assert not os.path.lexists(link("s", ".agents")), "다른 에이전트 폴더에도 걸었다"
        assert overrides() == {"s": "user-invocable-only"}
        assert lines() == ["/.claude/skills/dmi", "/.claude/skills/s", "/.claude/skills/t"]
        assert open(exclude).read().startswith("mine\n")
        assert card()["p@m"]["split"] and card()["p@m"]["on"] and card()["p@m"]["parts"] == []
        assert [(x["name"], x["mode"], x["manual_only"]) for x in card()["p@m"]["skills"]] == [
            ("dmi", "always", True), ("s", "manual", False), ("t", "always", False)]
        out = missing()
        assert out["Claude Code"]["expected"] == 3 and not out["Claude Code"]["missing"], out
        assert out["Codex"]["expected"] == 0, out

        # .claude/skills를 관리에서 빼고 다시 적용하면, 링크 없이 플러그인만 꺼진 값이 남지 않는다
        assert hud.set_link_dirs(proj, [".agents/skills"])[0]
        apply()
        assert not linked() and switches() == {"enabledPlugins": {"q@m": True}}, switches()
        assert hud.set_link_dirs(proj, list(hud.GROUP_LINK_DIRS))[0]

        # s 제외: s는 링크가 없어 목록에도 호출에도 없다
        edit("exclude", "s", plugin="p@m")
        apply()
        assert linked() == ["dmi", "t"] and switches()["enabledPlugins"]["p@m"] is False
        assert lines() == ["/.claude/skills/dmi", "/.claude/skills/t"]

        # 플러그인 제외: 스킬 설정이 남아 있어도 아무것도 없다
        edit("exclude", "p@m", "plugin")
        apply()
        assert not linked() and not lines() and switches()["enabledPlugins"]["p@m"] is False
        assert hud.read_sets()["g"]["plugin_skills"] == {"p@m": {"s": "exclude"}}
        assert open(exclude).read() == "mine\n"

        # 모두 항상으로 되돌리면 링크·exclude 줄이 없어지고 플러그인이 켜지며, 해시도 처음과 같다
        edit("always", "p@m", "plugin")
        apply()
        assert linked() == ["dmi", "t"]
        edit("always", "s", plugin="p@m")
        assert "plugin_skills" not in hud.read_sets()["g"] and hud._group_definition_hash(hud.read_sets()["g"]) == plain
        apply()
        assert not linked() and not lines() and switches()["enabledPlugins"]["p@m"] is True and not overrides()

        # 다른 워크트리도 쓰는 동안에는 그 줄이 남고, 마지막 해제에서 블록이 없어지며 설정은 적용 전 값이 된다
        edit("manual", "s", plugin="p@m")
        apply()
        apply(at=other)
        edit("add", "p@m", "plugin", group="whole")
        apply("whole")
        assert not linked() and linked(other) == ["dmi", "s", "t"] and len(lines()) == 3
        assert switches()["enabledPlugins"]["p@m"] is True and not overrides(), overrides()
        apply()
        apply("")
        assert not linked() and len(lines()) == 3 and switches() == {"enabledPlugins": {"q@m": True}}, switches()
        apply("", at=other)
        assert not linked(other) and open(exclude).read() == "mine\n"

        # 플러그인 업데이트: 디스크 상태에 빠진 것으로 뜨고 다시 적용하면 새 버전에 건다
        apply()
        install("2")                                     # 옛 버전 폴더는 캐시에 남아 있다
        assert sorted(missing()["Claude Code"]["missing"]) == ["dmi", "s", "t"]
        apply()
        assert os.path.realpath(link("t")) == os.path.join(cache, "p@m", "2", "skills", "t")
        assert not missing()["Claude Code"]["missing"]
        apply("whole")                                  # 다른 그룹으로 전환
        assert not linked() and not lines() and switches()["enabledPlugins"]["p@m"] is True
        apply("")

        # 이름이 겹치면 아무것도 바꾸기 전에 그 이름을 말하며 실패한다
        before = (open(local).read(), open(exclude).read())

        def refused():
            ok, err = hud.assign_set("g", proj)
            assert not ok and err.startswith("s:"), err
            assert (open(local).read(), open(exclude).read()) == before and not os.path.islink(link("t")), err

        edit("add", "q@m", "plugin")
        edit("manual", "s", plugin="q@m")
        refused()                                       # 두 플러그인의 같은 폴더명
        edit("remove", "q@m", "plugin")
        make_skill(os.path.join(hud.HOME, ".agents", "skills"), "s")
        open(os.path.join(hud.HOME, ".agents", "skills", "s", "SKILL.md"), "a").write("mine\n")
        edit("add", "s", source=os.path.join(hud.HOME, ".agents", "skills", "s"))
        refused()                                       # 플러그인 스킬과 그룹의 다른 스킬
        edit("remove", "s")
        own = make_skill(os.path.join(proj, ".claude", "skills"), "s")
        open(os.path.join(own, "SKILL.md"), "a").write("project\n")
        refused()                                       # 프로젝트에 있는 다른 내용의 폴더
        shutil.rmtree(own)
        personal = make_skill(os.path.join(hud.CLAUDE_DIR, "skills"), "s")
        refused()                                       # 같은 이름의 다른 개인 스킬이 가린다
        assert "personal skill" in hud.assign_set("g", proj)[1]
        shutil.copy(os.path.join(cache, "p@m", "2", "skills", "s", "SKILL.md"), personal)
        apply()                                         # 내용이 같으면 통과한다
        apply("")
        before = (open(local).read(), open(exclude).read())
        shutil.rmtree(personal)

        # 링크를 만들지 못하면 되돌리고, 플러그인만 꺼진 상태를 남기지 않는다
        create = hud._create_skill_link
        hud._create_skill_link = lambda target, rel, name, source: "blocked" if name == "t" else create(target, rel, name, source)
        ok, err = hud.assign_set("g", proj)
        assert not ok and not linked() and (open(local).read(), open(exclude).read()) == before, err
        edit("add", "t", source=os.path.join(cache, "p@m", "2", "skills", "t"))    # 스킬로도 담은 경우
        ok, err = hud.assign_set("g", proj)
        hud._create_skill_link = create
        assert not ok and not linked() and (open(local).read(), open(exclude).read()) == before, err
        edit("remove", "t")

        # 스킬로 따로 담은 플러그인 스킬은 그 플러그인이 통째로 켜지지 않는 그룹에서만 이름 칠 때만이 된다
        source = os.path.join(cache, "q@m", "2", "skills", "s")
        edit("add", "s", group="loose", source=source)
        assert not card("loose")["s"]["plugin_skill"]
        edit("manual", "s", group="loose")
        apply("loose")
        assert os.path.realpath(link("s")) == source and overrides()["s"] == "user-invocable-only"
        assert switches()["enabledPlugins"]["q@m"] is False
        edit("always", "s", group="loose")
        edit("add", "q@m", "plugin", group="loose")
        ok, err = hud.modify_group("manual", "loose", "s", "skill")
        assert not ok and card("loose")["s"]["plugin_skill"], err
        apply("")

        # 사용자가 블록 끝 표시를 지워도 해제가 사용자 규칙을 지우지 않는다
        apply()
        text = open(exclude).read().replace("# Agent HUD Task Group: end\n", "")
        open(exclude, "w").write(text + "user-rule\n")
        apply()
        apply("")
        assert "user-rule\n" in open(exclude).read() and open(exclude).read().startswith("mine\n")

        # 해제 때 exclude를 못 쓰면, 다시 해제할 때 블록이 지워진다
        open(exclude, "w").write("mine\n")
        apply()
        replace = hud._replace_text

        def read_only(path, text):
            if path == exclude:
                raise OSError("read only")
            replace(path, text)

        hud._replace_text = read_only
        ok, err = hud.assign_set("", proj)
        hud._replace_text = replace
        assert not ok and lines(), err
        apply("")
        assert open(exclude).read() == "mine\n"

        # .claude/skills가 .agents/skills를 가리키는 체크아웃에서도 해제가 링크와 블록을 지운다
        linked_repo = os.path.join(tmp, "linked-repo")
        os.makedirs(os.path.join(linked_repo, ".agents", "skills"))
        os.makedirs(os.path.join(linked_repo, ".claude"))
        os.symlink("../.agents/skills", os.path.join(linked_repo, ".claude", "skills"))
        subprocess.run(["git", "-C", linked_repo, "init", "-q"], check=True)
        shared = os.path.join(linked_repo, ".git", "info", "exclude")
        apply(at=linked_repo)
        assert sorted(os.listdir(os.path.join(linked_repo, ".agents", "skills"))) == ["dmi", "s", "t"]
        assert "/.agents/skills/s\n" in open(shared).read()
        apply(at=linked_repo)
        apply("", at=linked_repo)
        assert not os.listdir(os.path.join(linked_repo, ".agents", "skills")) and "Agent HUD" not in open(shared).read()

        # 플러그인이 싣지 않는 중첩 SKILL.md는 카드에 뜨지 않고 링크되지 않는다. 선언한 경로는 싣는다
        root = os.path.join(cache, "p@m", "2")
        for folder in ("skills/group/declared", "skills/group/hidden", "extra/under", "market/listed"):
            make_skill(os.path.join(root, os.path.dirname(folder)), os.path.basename(folder))
        os.makedirs(os.path.join(root, ".claude-plugin"))
        json.dump({"skills": ["./skills/group/declared", "./extra", "../.."]},
                  open(os.path.join(root, ".claude-plugin", "plugin.json"), "w"))
        market = os.path.join(tmp, "market", ".claude-plugin")
        os.makedirs(market)
        json.dump({"plugins": [{"name": "p", "skills": "./market/listed"}]},
                  open(os.path.join(market, "marketplace.json"), "w"))
        json.dump({"m": {"installLocation": os.path.dirname(market)}},
                  open(os.path.join(hud.CLAUDE_DIR, "plugins", "known_marketplaces.json"), "w"))
        loaded = ["declared", "dmi", "listed", "s", "t", "under"]
        assert [x["name"] for x in card()["p@m"]["skills"]] == loaded
        apply()
        assert sorted(os.listdir(os.path.join(proj, ".claude", "skills"))) == loaded
        ok, err = hud.modify_group("exclude", "g", "hidden", "skill", plugin="p@m")
        assert not ok, "싣지 않는 스킬의 설정을 받았다"
        apply("")

        # MCP도 plugin 인자로 같은 설정을 쓴다
        assert hud._mcp_edit_task_group("whole", "exclude", member="t", plugin="p@m")["plugin_skills"] == {"p@m": {"t": "exclude"}}
        assert "plugin_skills" not in hud._mcp_edit_task_group("whole", "always", member="t", plugin="p@m")
    finally:
        shutil.rmtree(tmp)


def plugin_env(tmp):
    """임시 HOME에 플러그인 p@m(스킬 s, t)을 깔고, git 프로젝트와 서버 모듈을 돌려준다."""
    fresh = importlib.util.spec_from_file_location("hud_leftovers", os.path.join(ROOT, "server.py"))
    hud = importlib.util.module_from_spec(fresh)
    fresh.loader.exec_module(hud)
    hud.HOME = os.path.join(tmp, "home")
    hud.CLAUDE_DIR = os.path.join(hud.HOME, ".claude")
    hud.MANAGED_SETTINGS = os.path.join(tmp, "managed.json")
    hud.MODES_FILE = os.path.join(tmp, "modes.json")
    hud.SETS_FILE = os.path.join(tmp, "sets.json")
    hud.PROJECTS_FILE = os.path.join(tmp, "projects.json")
    hud.LINK_DIRS_FILE = os.path.join(tmp, "link-dirs.json")
    hud._codex_config = lambda: {}
    cache = os.path.join(hud.CLAUDE_DIR, "plugins", "cache")

    def install(version="1", skills=("s", "t"), plugin="p@m"):
        name_, _, market = plugin.partition("@")
        root = os.path.join(cache, market, name_, version)         # Claude Code가 쓰는 캐시 배치
        for name in skills:
            make_skill(os.path.join(root, "skills"), name)
        os.makedirs(os.path.join(hud.CLAUDE_DIR, "plugins"), exist_ok=True)
        path = os.path.join(hud.CLAUDE_DIR, "plugins", "installed_plugins.json")
        data = json.load(open(path)) if os.path.exists(path) else {"plugins": {}}
        data["plugins"][plugin] = [{"installPath": root}]
        json.dump(data, open(path, "w"))
        return root

    proj = os.path.join(tmp, "repo")
    os.makedirs(proj)
    subprocess.run(["git", "-C", proj, "init", "-q"], check=True)
    return hud, install, proj


def check_leftovers():
    """플러그인 속 스킬 설정의 남은 경계: 실제로 싣는 스킬만 보인다."""
    tmp = os.path.realpath(tempfile.mkdtemp())
    try:
        hud, install, proj = plugin_env(tmp)
        root = install()
        make_skill(os.path.join(root, "skills", "group"), "hidden")      # Claude Code가 싣지 않는 중첩 폴더
        rows = hud.collect_skills({"project_dir": proj})["rows"]
        assert [s["id"] for r in rows if r["name"] == "p@m" for s in r["skills"]] == ["s", "t"], "싣지 않는 스킬이 스킬 탭에 보인다"
        assert "hidden" not in hud.skill_sources(proj) and "hidden" not in hud.skill_candidates()
        # 설치 기록이 여럿이면 첫 설치판의 스킬만 보인다(버전·구성 요소를 읽는 설치판과 같다)
        second = os.path.join(tmp, "second")
        make_skill(os.path.join(second, "skills"), "only-second")
        path = os.path.join(hud.CLAUDE_DIR, "plugins", "installed_plugins.json")
        data = json.load(open(path))
        data["plugins"]["p@m"].append({"installPath": second})
        json.dump(data, open(path, "w"))
        rows = hud.collect_skills({"project_dir": proj})["rows"]
        assert [s["id"] for r in rows if r["name"] == "p@m" for s in r["skills"]] == ["s", "t"]
        assert "only-second" not in hud.skill_sources(proj)
    finally:
        shutil.rmtree(tmp)


def check_update():
    """플러그인이 업데이트돼 설치 폴더가 바뀌어도 그 폴더를 고른 스킬이 새 판을 가리키고 다시 적용된다."""
    tmp = os.path.realpath(tempfile.mkdtemp())
    try:
        hud, install, proj = plugin_env(tmp)
        old = install("1")
        json.dump({"g": {"plugins": ["p@m"], "skills": ["s"], "sources": {"s": os.path.join(old, "skills", "s")},
                         "plugin_skills": {"p@m": {"t": "manual"}}}}, open(hud.MODES_FILE, "w"))
        ok, err = hud.assign_set("g", proj)
        assert ok, err
        new = install("2")                                  # 옛 폴더는 캐시에 남는다
        status = lambda: hud.collect_groups({"project_dir": proj})["groups"][0]["status"]["definition"]
        assert status() == "stale", "고른 폴더가 바뀐 것을 카드가 모른다"
        ok, err = hud.assign_set("g", proj)
        assert ok, err
        for name in ("s", "t"):
            assert os.path.realpath(os.path.join(proj, ".claude", "skills", name)) == os.path.join(new, "skills", name)
        assert status() == "current"
        ok, err = hud.assign_set("", proj)
        assert ok and not os.listdir(os.path.join(proj, ".claude", "skills")), err
        # 스킬이 plugin.json 이 선언한 다른 폴더로 옮겨 가도 같은 이름의 새 판 스킬을 가리킨다
        third = install("3", skills=("t",))
        make_skill(os.path.join(third, "extra"), "s")
        os.makedirs(os.path.join(third, ".claude-plugin"))
        json.dump({"skills": ["./extra"]}, open(os.path.join(third, ".claude-plugin", "plugin.json"), "w"))
        assert hud.read_sets()["g"]["sources"]["s"] == os.path.join(third, "extra", "s"), hud.read_sets()["g"]["sources"]
        ok, err = hud.assign_set("g", proj)
        assert ok, err
        assert os.path.realpath(os.path.join(proj, ".claude", "skills", "s")) == os.path.join(third, "extra", "s")
        # 새 판에서 사라졌으면 옛 폴더가 남아 있어도 없어짐으로 보인다
        fourth = install("4", skills=("t",))
        members = {m["name"]: m for m in hud.collect_groups({"project_dir": proj})["groups"][0]["members"]}
        assert members["s"]["missing"], members["s"]
    finally:
        shutil.rmtree(tmp)


def check_worktree_records():
    """git worktree move 뒤 새 경로에서 해제하면 원래대로 돌아가고, 지운 워크트리의 info/exclude 줄은 남지 않는다."""
    tmp = os.path.realpath(tempfile.mkdtemp())
    try:
        hud, install, proj = plugin_env(tmp)
        install()
        git = lambda *args: subprocess.run(["git", "-C", proj, "-c", "user.name=t", "-c", "user.email=t@t", *args],
                                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        git("commit", "-q", "--allow-empty", "-m", "start")
        first, second = os.path.join(tmp, "wt1"), os.path.join(tmp, "wt2")
        git("worktree", "add", "-q", "--detach", first)
        git("worktree", "add", "-q", "--detach", second)
        exclude = os.path.join(proj, ".git", "info", "exclude")
        lines = lambda: [l for l in open(exclude).read().splitlines() if l.startswith("/")]
        json.dump({"g": {"plugins": ["p@m"], "skills": [], "plugin_skills": {"p@m": {"s": "manual"}}}},
                  open(hud.MODES_FILE, "w"))
        for at in (first, second):
            ok, err = hud.assign_set("g", at)
            assert ok, err
        assert lines() == ["/.claude/skills/s", "/.claude/skills/t"]
        moved = os.path.join(tmp, "moved")
        git("worktree", "move", first, moved)
        group = lambda at: hud.collect_groups({"project_dir": at})["groups"][0]
        hud.known_projects = lambda: [proj, moved]
        assert hud._mcp_get_active_task_group(moved)["task_group"] == "g", "MCP 가 옮긴 워크트리의 적용을 모른다"
        assert group(moved)["assigned"], "옮긴 워크트리가 적용 중으로 보이지 않는다"
        ok, err = hud.assign_set("", moved)
        assert ok and not os.listdir(os.path.join(moved, ".claude", "skills")), err
        assert not json.load(open(os.path.join(moved, ".claude", "settings.local.json"))).get("skillOverrides")
        # 지운 워크트리의 줄은 다른 체크아웃을 볼 때 정리된다
        ok, err = hud.assign_set("g", moved)
        git("worktree", "remove", "--force", second)
        hud.collect_groups({"project_dir": moved})
        assert lines() == ["/.claude/skills/s", "/.claude/skills/t"]       # 옮긴 쪽이 쓰는 줄은 남는다
        ok, err = hud.assign_set("", moved)
        assert ok and "Agent HUD" not in open(exclude).read() and second not in json.load(open(hud.SETS_FILE + ".restore")), err

        # 지웠다 다시 만든 워크트리(같은 gitdir 이름)는 옛 적용 기록을 물려받지 않고, 사용자 링크를 지우지 않는다
        job_old, job_new = os.path.join(tmp, "a", "job"), os.path.join(tmp, "b", "job")
        git("worktree", "add", "-q", "--detach", job_old)
        ok, err = hud.assign_set("g", job_old); assert ok, err
        git("worktree", "remove", "--force", job_old)
        git("worktree", "add", "-q", "--detach", job_new)
        os.makedirs(os.path.join(job_new, ".claude", "skills"))
        os.symlink(os.path.join(hud.plugin_skills()["p@m"]["s"]), os.path.join(job_new, ".claude", "skills", "s"))
        assert not group(job_new)["assigned"], "새 워크트리가 지운 워크트리의 적용을 물려받았다"
        ok, err = hud.assign_set("", job_new)
        assert os.path.islink(os.path.join(job_new, ".claude", "skills", "s")), "사용자의 링크를 지웠다"
        assert job_old not in json.load(open(hud.SETS_FILE + ".restore"))
        git("worktree", "remove", "--force", job_new)
        hud.collect_groups({"project_dir": moved})

        # 이동했지만 아직 열지 않은 체크아웃의 줄은 다른 체크아웃이 적용해도 남고, 정리가 실패하면 다음에 다시 한다
        json.dump({**json.load(open(hud.MODES_FILE)), "h": {"plugins": ["p@m"], "skills": [],
                                                           "plugin_skills": {"p@m": {"t": "exclude"}}}}, open(hud.MODES_FILE, "w"))
        ok, err = hud.assign_set("g", moved); assert ok, err
        third = os.path.join(tmp, "wt3")
        git("worktree", "add", "-q", "--detach", third)
        ok, err = hud.assign_set("h", third); assert ok, err
        far = os.path.join(tmp, "far")
        git("worktree", "move", moved, far)
        ok, err = hud.assign_set("h", third); assert ok, err
        assert "/.claude/skills/t" in lines(), "옮기고 아직 열지 않은 체크아웃의 줄이 빠졌다"
        open(exclude, "a").write("")
        git("worktree", "remove", "--force", far)
        write_json = hud.write_json

        def fail_restore(path, *args, **kw):
            if path.endswith(".restore"):
                raise OSError("injected")
            write_json(path, *args, **kw)

        hud.write_json = fail_restore
        try:
            hud.collect_groups({"project_dir": third})
        except OSError:
            pass
        hud.write_json = write_json
        assert moved in json.load(open(hud.SETS_FILE + ".restore")) and "/.claude/skills/t" not in lines()
        hud.collect_groups({"project_dir": third})
        assert moved not in json.load(open(hud.SETS_FILE + ".restore"))

        # 블록 안에 사용자가 넣은 줄은 블록 밖으로 남는다
        text = open(exclude).read().replace("# Agent HUD Task Group: end\n", "/artifacts/\n# Agent HUD Task Group: end\n")
        open(exclude, "w").write(text)
        ok, err = hud.assign_set("", third); assert ok, err
        assert open(exclude).read().count("/artifacts/") == 1 and "Agent HUD" not in open(exclude).read()

        # 저장소의 info 폴더가 다른 곳을 가리키면 그쪽 파일에 쓰지 않는다
        other_repo = os.path.join(tmp, "other-repo")
        os.makedirs(other_repo)
        subprocess.run(["git", "-C", other_repo, "init", "-q"], check=True)
        real_info = os.path.join(tmp, "elsewhere-info")
        os.makedirs(real_info)
        shutil.rmtree(os.path.join(other_repo, ".git", "info"))
        os.symlink(real_info, os.path.join(other_repo, ".git", "info"))
        try:
            hud._write_git_excludes(other_repo, {other_repo: {"excludes": ["/.claude/skills/x"]}})
            raise AssertionError("링크된 info 에 썼다")
        except ValueError:
            assert not os.listdir(real_info)
    finally:
        shutil.rmtree(tmp)


def check_user_links():
    """나눠 켜지 않는 그룹에서 제외한 스킬을 사용자가 직접 링크해 둬도 적용·해제가 그 링크를 지우지 않는다."""
    tmp = os.path.realpath(tempfile.mkdtemp())
    try:
        hud, install, proj = plugin_env(tmp)
        for name in ("a", "b"):
            make_skill(os.path.join(hud.HOME, ".agents", "skills"), name)
        os.makedirs(hud.CLAUDE_DIR, exist_ok=True)
        json.dump({"g": {"plugins": [], "skills": ["a", "b"], "excluded": ["b"]}}, open(hud.MODES_FILE, "w"))
        ok, err = hud.link_skill("b", True, proj)
        assert ok, err
        link = lambda name, d=".agents/skills": os.path.islink(os.path.join(proj, d, name))
        for at in ("g", "g", ""):
            ok, err = hud.assign_set(at, proj)
            assert ok, err
            assert link("b") and link("b", ".claude/skills"), f"{at or '해제'}가 사용자가 건 링크를 지웠다"
        assert not link("a")
    finally:
        shutil.rmtree(tmp)


def check_builtin_names():
    """플러그인 스킬이 Claude Code 내장 스킬 이름과 같으면 내장을 가리지 않도록 별칭으로 링크하고, 해제가 그 링크를 지운다."""
    tmp = os.path.realpath(tempfile.mkdtemp())
    try:
        hud, install, proj = plugin_env(tmp)
        root = install(skills=("s", "code-review"))
        json.dump({"g": {"plugins": ["p@m"], "skills": [], "plugin_skills": {"p@m": {"code-review": "manual"}}}},
                  open(hud.MODES_FILE, "w"))
        skills = os.path.join(proj, ".claude", "skills")
        local = os.path.join(proj, ".claude", "settings.local.json")
        ok, err = hud.assign_set("g", proj)
        assert ok, err
        assert sorted(os.listdir(skills)) == ["p-code-review", "s"], "내장 이름과 같은 스킬이 그 이름으로 링크됐다"
        assert os.path.realpath(os.path.join(skills, "p-code-review")) == os.path.join(root, "skills", "code-review")
        assert json.load(open(local))["skillOverrides"] == {"p-code-review": "user-invocable-only"}, "내장 이름에 설정을 썼다"
        assert "/.claude/skills/p-code-review" in open(os.path.join(proj, ".git", "info", "exclude")).read()
        card = hud.collect_groups({"project_dir": proj})["groups"][0]
        shown = {s["name"]: s.get("alias") for s in card["members"][0]["skills"]}
        assert shown == {"code-review": "p-code-review", "s": None}, shown
        assert card["override_drift"] == [] and hud._group_disk_outcome(proj, "g", hud.collect_skills(
            {"project_dir": proj})["rows"])["Claude Code"]["missing"] == []
        # 스킬 탭·스위치·스냅샷도 같은 링크 이름을 쓴다. 내장 이름(code-review)에는 아무것도 쓰지 않는다
        row = next(x for r in hud.collect_skills({"project_dir": proj})["rows"] if not r["name"] for x in r["skills"]
                   if x["folder"] == "p-code-review")
        assert row["override"] == "user-invocable-only" and row["folder"] == "p-code-review", row
        ok, err = hud.snapshot_group("snap", proj)
        assert ok, err
        assert hud.read_sets()["snap"]["manual"] == ["p-code-review"], hud.read_sets()["snap"]
        ok, err = hud.set_skill_overrides({row["folder"]: False}, proj)
        assert ok, err
        assert json.load(open(local))["skillOverrides"] == {"p-code-review": "off"}
        ok, err = hud.set_skill_overrides({row["folder"]: True}, proj)
        assert ok, err
        ok, err = hud.assign_set("", proj)
        assert ok and not os.listdir(skills) and not json.load(open(local)).get("skillOverrides"), err
        # 두 플러그인이 같은 내장 이름을 주면 링크 이름이 둘이고 설정도 각각 쓴다
        install(skills=("code-review",), plugin="q@m")
        json.dump({"g": {"plugins": ["p@m", "q@m"], "skills": [],
                         "plugin_skills": {"p@m": {"code-review": "manual"}, "q@m": {"code-review": "manual"}}}},
                  open(hud.MODES_FILE, "w"))
        ok, err = hud.assign_set("g", proj)
        assert ok, err
        assert json.load(open(local))["skillOverrides"] == {"p-code-review": "user-invocable-only",
                                                            "q-code-review": "user-invocable-only"}
        assert hud.collect_groups({"project_dir": proj})["groups"][0]["override_drift"] == []
        ok, err = hud.assign_set("", proj)
        assert ok, err
        # 별칭을 도입하기 전에 적용한 그룹은 다시 적용하라고 알리고, 다시 적용하면 옛 링크가 별칭으로 바뀐다
        json.dump({"g": {"plugins": ["p@m"], "skills": [], "plugin_skills": {"p@m": {"code-review": "manual"}}}},
                  open(hud.MODES_FILE, "w"))
        builtin = hud.BUILTIN_SKILLS
        hud.BUILTIN_SKILLS = frozenset()
        ok, err = hud.assign_set("g", proj)
        hud.BUILTIN_SKILLS = builtin
        assert ok and "code-review" in os.listdir(skills), err
        state = lambda: hud.collect_groups({"project_dir": proj})["groups"][0]["status"]["definition"]
        assert state() == "stale", "별칭 도입 전에 적용한 그룹이 현재로 보인다"
        ok, err = hud.assign_set("g", proj)
        assert ok and "code-review" not in os.listdir(skills) and "p-code-review" in os.listdir(skills) and state() == "current", err
        # 같은 스킬을 스킬로도 담았으면 그 이름 그대로 링크되고 카드도 별칭을 안내하지 않는다
        src = os.path.join(hud.plugin_skills()["p@m"]["code-review"])
        data = json.load(open(hud.MODES_FILE))
        data["g"].update(skills=["code-review"], sources={"code-review": src})
        json.dump(data, open(hud.MODES_FILE, "w"))
        ok, err = hud.assign_set("g", proj)
        assert ok and "code-review" in os.listdir(skills), err
        shown = {s["name"]: s["alias"] for s in hud.collect_groups({"project_dir": proj})["groups"][0]["members"][0]["skills"]}
        assert shown["code-review"] is None, shown
    finally:
        shutil.rmtree(tmp)


def check_drift():
    """적용 뒤 누가 skillOverrides를 직접 바꾸면 카드가 어느 스킬이 그룹 설정과 다른지 알린다."""
    tmp = os.path.realpath(tempfile.mkdtemp())
    try:
        hud, install, proj = plugin_env(tmp)
        install()
        json.dump({"g": {"plugins": ["p@m"], "skills": [], "plugin_skills": {"p@m": {"s": "manual"}}}},
                  open(hud.MODES_FILE, "w"))
        local = os.path.join(proj, ".claude", "settings.local.json")
        drift = lambda: hud.collect_groups({"project_dir": proj})["groups"][0]["override_drift"]
        ok, err = hud.assign_set("g", proj)
        assert ok, err
        assert drift() == []
        data = json.load(open(local))
        data["skillOverrides"].update(s="off", t="user-invocable-only")
        json.dump(data, open(local, "w"))
        assert drift() == [{"name": "s", "expected": "manual", "actual": "exclude"},
                           {"name": "t", "expected": "always", "actual": "manual"}], drift()
        hud.assign_set("g", proj)
        assert drift() == []
        # 그룹에 없어 적용이 제외로 쓴 스킬을 다시 켜도 알린다. 공유 설정의 name-only 도 적용이 이긴다
        make_skill(os.path.join(hud.CLAUDE_DIR, "skills"), "own")
        os.makedirs(os.path.join(proj, ".claude"), exist_ok=True)
        shared = os.path.join(proj, ".claude", "settings.json")
        json.dump({"skillOverrides": {"t": "name-only"}}, open(shared, "w"))
        ok, err = hud.assign_set("g", proj)
        assert ok and hud.skill_overrides(proj)[0]["own"] == "off" and hud.skill_overrides(proj)[0]["t"] == "on", err
        assert drift() == []
        data = json.load(open(local)); data["skillOverrides"]["own"] = "on"; json.dump(data, open(local, "w"))
        assert drift() == [{"name": "own", "expected": "exclude", "actual": "always"}], drift()
        # .claude/skills 를 관리하지 않으면 적용이 Claude 설정을 쓰지 않으므로 알릴 것도 없다
        assert hud.set_link_dirs(proj, [".agents/skills"])[0]
        assert drift() == []
    finally:
        shutil.rmtree(tmp)


def check_gone():
    """업데이트로 사라진 스킬의 설정과 지금 설치돼 있지 않은 구성원이 카드에서 없어짐으로 보인다."""
    tmp = os.path.realpath(tempfile.mkdtemp())
    try:
        hud, install, proj = plugin_env(tmp)
        install()
        local = os.path.join(proj, ".claude", "settings.local.json")
        links = lambda: sorted(os.listdir(os.path.join(proj, ".claude", "skills"))) if os.path.isdir(
            os.path.join(proj, ".claude", "skills")) else []
        card = lambda: {m["name"]: m for g in hud.collect_groups({"project_dir": proj})["groups"] for m in g["members"]}
        json.dump({"g": {"plugins": ["p@m"], "skills": [], "plugin_skills": {"p@m": {"old": "manual"}}}},
                  open(hud.MODES_FILE, "w"))
        # 설정한 스킬이 사라졌어도 플러그인은 계속 나눠 켠다(부르는 이름이 /s 에서 /p:s 로 바뀌지 않는다)
        ok, err = hud.assign_set("g", proj)
        assert ok and links() == ["s", "t"] and json.load(open(local))["enabledPlugins"]["p@m"] is False, (ok, err)
        members = card()
        data = json.load(open(hud.MODES_FILE))
        data["g"].update(plugins=["p@m", "gone@m"], skills=["nope"])
        json.dump(data, open(hud.MODES_FILE, "w"))
        members = card()
        assert members["p@m"]["split"] and [(s["name"], s["mode"], s.get("missing")) for s in members["p@m"]["skills"]] == [
            ("s", "always", None), ("t", "always", None), ("old", "manual", True)], members["p@m"]["skills"]
        # 지금 없는 플러그인·스킬은 숨기지 않고 없어짐으로 보인다
        assert members["gone@m"]["missing"] and members["nope"]["missing"], members
        assert "missing" not in members["p@m"]
        ok, err = hud.modify_group("remove", "g", "gone@m"); assert ok, err
        ok, err = hud.modify_group("remove", "g", "nope", "skill"); assert ok, err
        # .claude/skills를 관리하지 않으면 속 스킬 설정은 적용되지 않는다고 카드가 알린다
        group = lambda: hud.collect_groups({"project_dir": proj})["groups"][0]
        assert not group()["split_blocked"]
        assert hud.set_link_dirs(proj, [".agents/skills"])[0]
        assert group()["split_blocked"]
        assert hud.set_link_dirs(proj, list(hud.GROUP_LINK_DIRS))[0]
        # 「항상」을 누르면 설정이 지워지고, 하나도 안 남으면 통째로 켠다
        ok, err = hud.modify_group("always", "g", "old", "skill", plugin="p@m")
        assert ok, err
        hud.assign_set("g", proj)
        assert links() == [] and json.load(open(local))["enabledPlugins"]["p@m"] is True
    finally:
        shutil.rmtree(tmp)


if __name__ == "__main__":
    main()
    check_plugin_skills()
    check_leftovers()
    check_gone()
    check_drift()
    check_update()
    check_worktree_records()
    check_user_links()
    check_builtin_names()
