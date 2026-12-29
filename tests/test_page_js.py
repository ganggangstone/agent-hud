"""페이지에 실린 자바스크립트가 문법적으로 성립하는지 본다.
   여기가 깨지면 대시보드는 200을 돌려주고 헤더만 그린 채 아무것도 안 나온다 --
   파이썬 테스트도 curl도 전부 통과하므로 이 검사가 없으면 아무도 못 잡는다.
   python3 tests/test_page_js.py"""
import importlib.util, json, os, re, shutil, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("hud", os.path.join(ROOT, "server.py"))
hud = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hud)


def with_page_helpers(script):
    # 개별 함수를 떼어 검사할 때 실제 공용 상태 함수를 함께 싣는다.
    core = open(os.path.join(ROOT, 'hud_activity/page/core.js')).read()
    prefix = ''
    if 'function rememberDetails(' not in script:
        prefix += core[core.index('const detailOpen'):core.index('\n}', core.index('function rememberDetails')) + 2] + '\n'
    if 'const pollingPauses = ' not in script:
        start = core.index('const pollingPauses = ')
        prefix += core[start:core.index('function rerender()', start)]
    if 'runAction(' in script and 'async function runAction(' not in script:
        prefix += core[core.index('function showActionError('):core.index('async function forgetProject(')]
    if 'fetchTimed(' in script and 'async function fetchTimed(' not in script:
        prefix += core[core.index('async function fetchTimed('):core.index('async function postJSON(')]
    return prefix + '\n' + script


WT_HARNESS = r"""
class El {
  constructor(tag){ this.tag = tag; this.children = []; this.style = {}; this.dataset = {}; this.className = ''; this._text = ''; this.open = false; this.disabled = false; }
  appendChild(c){ this.children.push(c); return c; }
  set textContent(v){ this.children = []; this._text = String(v); }
  get textContent(){ return this._text + this.children.map(c => c.textContent).join(''); }
  find(pred, out = []){ for(const c of this.children){ if(pred(c)) out.push(c); c.find(pred, out); } return out; }
  querySelectorAll(tag){ return this.find(c => c.tag === tag); }
}
const document = { createElement: tag => new El(tag), createTextNode: s => { const e = new El('#text'); e._text = s; return e; },
  addEventListener: (type, fn) => { (globalThis.__listeners ||= {})[type] = fn; } };
const assert = require('assert');
const alert = () => {}, confirm = () => globalThis.__confirm !== false, fetch = async () => ({ok: true, json: async () => ({})});
async function rerender(){}
__T__
let lang = 'en'; function t(){ return T[lang]; }
__STATE__
__FNS__
const PROJECT = '/repo';
const states = [['a','.agents/skills','linked'],['a','.claude/skills','conflict'],
  ['b','.agents/skills','original'],['b','.claude/skills','missing']];
const mkW = () => ({
  can_apply: true, enabled: false, poll_seconds: 5, query_failed: false,
  config: {skills: [{name:'a',source:'/s1/a'},{name:'b',source:'/s1/b'}], dirs: ['.agents/skills','.claude/skills']},
  skills: [{name:'a',source:'/s1/a'},{name:'a',source:'/s2/a'},{name:'b',source:'/s1/b'},{name:'c',source:'/s1/c'}],
  rows: [{path:'/wt1', branch:'x', mode:'inherit', available:true, result:{at:1, error:'boom'},
          skills: states.map(([name,dir,state]) => ({name,dir,state}))}]
});
const render = (w = mkW(), project = PROJECT) => { const c = new El('div'); renderWorktrees(c, w, project); return c; };
const btn = (c, text) => c.find(e => e.tag === 'button' && e.textContent === text)[0];
const skillRow = (c, name) => c.find(e => e.className === 'wt-skill' && e.dataset.name === name)[0];
const detailOf = c => c.find(e => e.tag === 'details' && e.className === 'wt-detail')[0];

let c = render();
// 1. 접힌 상태: 폴더별 개수 요약, 경고 상태는 스킬/폴더/상태가 보인다
const line = c.find(e => e.className === 'wt-row')[0];
const dim = line.find(e => e.className === 'dim')[0];
assert(dim.textContent.includes('.agents/skills: Connected 1, Source folder 1'), dim.textContent);
assert(dim.textContent.includes('.claude/skills: Different source 1, Missing 1'), dim.textContent);
assert(!dim.textContent.includes('a (.agents/skills)'), 'old per-skill list remains');
assert(dim.textContent.includes('boom'), 'result error lost');
const details = detailOf(line);
const warn = line.find(e => e.className === 'wt-warn')[0];
assert(warn && !details.find(e => e === warn).length, 'warning must be outside details');
assert(warn.textContent.includes('a') && warn.textContent.includes('.claude/skills') && warn.textContent.includes('Different source'), warn.textContent);
assert(!warn.textContent.includes('Missing') && !warn.textContent.includes('Connected'), warn.textContent);
// 2. 상세 표: 스킬 한 행, 폴더별 상태 열, 처음엔 접힘
assert.strictEqual(details.open, false);
const rows = details.find(e => e.tag === 'tr').map(tr => tr.children.map(td => td.textContent));
assert.deepStrictEqual(rows, [[T.en.wt_skill_col, '.agents/skills', '.claude/skills'],
  ['a','Connected','Different source'], ['b','Source folder','Missing']]);
// 3. 폴링 재렌더 뒤에도 프로젝트+워크트리별 펼침 유지
details.open = true; details.ontoggle();
assert.strictEqual(detailOf(render()).open, true);
assert.strictEqual(detailOf(render(mkW(), '/other')).open, false);
// 3b. 원본 경로 details: 처음엔 접힘, 열면 재렌더 뒤에도 유지, 다른 project는 접힘. 표 머리는 th scope=col
const srcOf = cc => skillRow(cc, 'c').find(e => e.tag === 'details')[0];
assert.strictEqual(srcOf(c).open, false);
const src = srcOf(render()); src.open = true; src.ontoggle();
assert.strictEqual(srcOf(render()).open, true);
assert.strictEqual(srcOf(render(mkW(), '/other')).open, false);
const ths = details.find(e => e.tag === 'th');
assert.strictEqual(ths.length, 3);
assert(ths.every(th => th.scope === 'col'));
// 4. 저장된 구성은 워크트리 목록 제목으로 표시한다.
assert.strictEqual(c.find(e => e.tag === 'h3' && e.textContent === T.en.wt_targets).length, 1);
const auto = render({...mkW(), enabled: true});
assert(btn(auto, T.en.wt_auto_on).className.includes('btn-on'));
assert.strictEqual(btn(auto, T.en.wt_auto_off).disabled, false);
// 5. 같은 이름 다른 원본: 한 행, select로 원본 선택, draft 유지, 이름당 하나
assert.deepStrictEqual(c.find(e => e.className === 'wt-skill').map(e => e.dataset.name), ['a','b','c']);
const sel = skillRow(c, 'a').find(e => e.tag === 'select')[0];
assert.deepStrictEqual(sel.children.map(o => o.value), ['/s1/a','/s2/a']);
assert.strictEqual(sel.value, '/s1/a');
assert(!skillRow(c, 'c').find(e => e.tag === 'select').length, 'single source needs no select');
assert(skillRow(c, 'c').find(e => e.tag === 'details')[0].textContent.includes('/s1/c'), 'full source in details');
const draft = worktreeDrafts[PROJECT];
draft.preview = {ok: true, rows: []};
sel.value = '/s2/a'; sel.onchange();
assert.deepStrictEqual(draft.skills.filter(s => s.name === 'a'), [{name:'a',source:'/s2/a'}]);
assert.strictEqual(draft.preview, null, 'select change must invalidate preview');
assert.strictEqual(btn(c, T.en.wt_apply).disabled, true);
assert.strictEqual(skillRow(render(), 'a').find(e => e.tag === 'select')[0].value, '/s2/a');
// 체크 변경도 미리보기를 무효화하고 이름당 하나만 남긴다
draft.preview = {ok: true, rows: []};
const cb = skillRow(c, 'b').find(e => e.tag === 'input')[0];
cb.checked = false; cb.onchange();
assert(!draft.skills.some(s => s.name === 'b') && draft.preview === null);
cb.checked = true; cb.onchange();
assert.deepStrictEqual(draft.skills.filter(s => s.name === 'b'), [{name:'b',source:'/s1/b'}]);
// 6. 인덱스에 없는 저장된 원본도 한 행 안에서 유지
worktreeDrafts[PROJECT].skills = [{name:'a',source:'/gone/a'}];
const gone = skillRow(render(), 'a').find(e => e.tag === 'select')[0];
assert.deepStrictEqual(gone.children.map(o => o.value), ['/s1/a','/s2/a','/gone/a']);
assert.strictEqual(gone.value, '/gone/a');
// ko에서도 키 누락 없이 그려진다
lang = 'ko'; render(); lang = 'en';
"""


def check_worktrees(js):
    """renderWorktrees를 최소 DOM 위에서 실제로 실행한다."""
    post_json = re.search(r"async function postJSON.*?\n}\n", js, re.S).group(0)
    fns = post_json + js[js.index("function wtState"):js.index("async function tick()")]
    state = js[js.index("const worktreeDrafts"):js.index("let worktreeOpen = false;")] + "let worktreeOpen = false;"
    table = re.search(r"const T = \{.*?\n\};", js, re.S).group(0)
    script = WT_HARNESS.replace("__T__", table).replace("__STATE__", state).replace("__FNS__", fns)
    r = subprocess.run([shutil.which("node"), "-"], input=with_page_helpers(script), capture_output=True, text=True)
    assert r.returncode == 0, f"renderWorktrees 실행 검사 실패:\n{r.stderr}"


TOK_CHECKS = r"""
const AGENTS = ['Claude Code', 'Antigravity', 'Codex'];
const full = {state: 'ok', encoding: 'o200k_base', setup: 'x', skills: 8, measured: 8, total: 1234,
  agents: {'Claude Code': {skills: 4, measured: 4, tokens: 17}, 'Antigravity': {skills: 3, measured: 3, tokens: 19}, 'Codex': {skills: 0, measured: 0, tokens: 0}}};
const ok = full;
const part = {...full, measured: 7, agents: {'Claude Code': {skills: 4, measured: 3, tokens: 17},
  'Antigravity': {skills: 3, measured: 0, tokens: 0}, 'Codex': {skills: 1, measured: 1, tokens: 5}}};
const draw = (tk, agents = AGENTS) => { const c = new El('div'); renderTokens(c, tk, agents); return c.children[0]; };
// 1. 전체와 부분 집계를 숫자로 구분하고 측정 기준은 제목에 남긴다.
let box = draw(full);
assert.strictEqual(box.textContent, '8 skills · ≈1,234 tokens');
assert(box.title.includes('o200k_base') && box.title.includes('skill names and descriptions'), box.title);
box = draw(part);
assert.strictEqual(box.textContent, '7/8 skills counted · ≈1,234 tokens');
box = draw({...full, skills: 1, measured: 0, total: 0, agents: {}});
assert.strictEqual(box.textContent, '0/1 skills counted');
box = draw({...full, skills: 0, measured: 0, total: 0, agents: {}});
assert.strictEqual(box.textContent, '0 skills · ≈0 tokens');
// 2. 미측정 원인과 실행할 setup 명령을 유지한다.
for(const state of ['setup', 'import', 'cache', 'download', 'error', 'weird']){
  box = draw({...ok, state, total: null, setup: 'agent-hud tokens setup'});
  assert(box.textContent.includes(T.en.tok_hint[state] || T.en.tok_hint.error));
  if(state === 'setup') assert.strictEqual(box.textContent.split(T.en.tok_setup_details).length - 1, 1);
  assert(!/\b0 tokens|1,234|17/.test(box.textContent), box.textContent);
  const fold = box.find(e => e.tag === 'details')[0];
  assert.strictEqual(fold.open, false);
  assert.strictEqual(fold.find(e => e.tag === 'code')[0].textContent, 'agent-hud tokens setup');
  assert(fold.find(e => e.tag === 'button' && e.textContent === T.en.tok_copy).length);
}
assert.strictEqual(draw(null), undefined);
// 3. 스킬 뱃지: 숫자는 숫자로, 못 센 스킬은 n/a, 측정이 꺼져 있으면 아무것도 안 붙인다
assert.strictEqual(tokTag({tokens: 1502}, ok).textContent, '1,502 tok');
assert.strictEqual(tokTag({tokens: null}, ok).textContent, T.en.tok_skill_na);
assert.strictEqual(tokTag({tokens: null}, {state: 'setup'}), null);
assert.strictEqual(tokTag({tokens: 5}, null), null);
// 4. ko에서도 키 누락 없이 그려진다
lang = 'ko';
assert.strictEqual(draw(ok).textContent, '스킬 8개 · 약 1,234토큰');
assert.strictEqual(draw(part).textContent, '스킬 8개 중 7개 · 약 1,234토큰');
assert.strictEqual(draw({...full, skills: 1, measured: 0, total: 0}).textContent, '스킬 1개 · 토큰 미측정');
for(const state of ['setup', 'import', 'cache', 'download', 'error']) draw({...ok, state, total: null});
assert(tokTag({tokens: 3}, ok).textContent.includes('3'));
"""


def check_tokens(js):
    """renderTokens/tokTag를 같은 최소 DOM 위에서 실제로 실행한다."""
    fns = re.search(r"function tokTag.*?\nfunction renderTokens.*?\n}\n", js, re.S).group(0)
    table = re.search(r"const T = \{.*?\n\};", js, re.S).group(0)
    head = WT_HARNESS.split("__T__")[0]
    script = (head + table + "\nlet lang = 'en'; function t(){ return T[lang]; }\n"
              "const shortAgent = a => a.replace(' CLI','');\n" + fns + TOK_CHECKS)
    r = subprocess.run([shutil.which("node"), "-"], input=with_page_helpers(script), capture_output=True, text=True)
    assert r.returncode == 0, f"renderTokens 실행 검사 실패:\n{r.stderr}"


def check_skill_switch(js):
    """스위치 상태: off는 머리말이 수동 전용이어도 제외로 보이고, 수동 전용은 제외로만 바꿀 수 있다."""
    m = re.search(r"function skillSwitch\(s\)\{.*?\n\}", js, re.S)
    assert m, "skillSwitch가 없다"
    cases = [
        ({"override": "off", "enabled": False, "manual_only": True}, ["off", "on"]),
        ({"override": "on", "enabled": True, "manual_only": True}, ["manual", "off"]),
        ({"override": "user-invocable-only", "enabled": False, "manual_only": True}, ["manual", "off"]),
        ({"override": "on", "enabled": True, "manual_only": False}, ["on", "user-invocable-only"]),
        ({"override": "user-invocable-only", "enabled": False, "manual_only": False}, ["manual", "off"]),
        ({"override": "off", "enabled": False, "manual_only": False}, ["off", "on"]),
        ({"override": "name-only", "enabled": True, "manual_only": False}, ["name_only", "user-invocable-only"]),
        ({"override": "name-only", "enabled": True, "manual_only": True}, ["manual", "off"]),
    ]
    script = m.group(0) + "\nconst cases = " + json.dumps(cases) + \
        "\nfor(const [s, want] of cases){ const g = skillSwitch(s); if(g.st !== want[0] || g.next !== want[1]) throw new Error(JSON.stringify([s, g])); }"
    r = subprocess.run([shutil.which("node"), "-"], input=with_page_helpers(script), capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def check_post_json(js):
    method = re.search(r"async function postJSON.*?\n}\n", js, re.S).group(0)
    script = method + """
const assert = require('assert');
const requests = [];
const fetch = async (...args) => {
  requests.push(args);
  return {ok: true, json: async () => ({ok: true})};
};
(async () => {
  assert.deepStrictEqual(await postJSON('/api/pick-folder'), {ok: true});
  await postJSON('/api/activate', {group: 'video', scope: 'repo'});
  assert(requests.every(([, options]) => options.signal instanceof AbortSignal));
  assert.deepStrictEqual(requests.map(([url, {signal, ...options}]) => [url, options]), [
    ['/api/pick-folder', {method: 'POST', body: undefined}],
    ['/api/activate', {method: 'POST', body: '{"group":"video","scope":"repo"}'}]
  ]);
})().catch(e => { console.error(e); process.exitCode = 1; });
"""
    result = subprocess.run([shutil.which("node"), "-"], input=with_page_helpers(script), capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def check_fixed_skill(js):
    head = WT_HARNESS.split("__T__")[0]
    method = re.search(r"function fixedSkillHelp.*?\n}\n", js, re.S).group(0)
    select_tab = re.search(r"function selectTab.*?\n}\n", js, re.S).group(0)
    table = re.search(r"const T = \{.*?\n\};", js, re.S).group(0)
    script = head + table + select_tab + method + """
const t = () => T.en;
const helpOpen = {};
const localStorage = {setItem(){}};
let activeTab = 'Skills';
function renderTabs(){}
function renderOnboarding(){}
const lastState = null;
const row = new El('div');
assert.strictEqual(fixedSkillHelp(row, {id:'ordinary'}), null);
assert.strictEqual(row.children.length, 0);
const help = fixedSkillHelp(row, {id:'plugin:skill', fixed:'codex-global'});
const button = row.children[0];
assert.strictEqual(button.className, 'skt-fixed');
assert.strictEqual(button.textContent, T.en.fixed_codex_label);
assert.strictEqual(help.style.display, 'none');
button.onclick({stopPropagation(){}});
assert.strictEqual(help.style.display, '');
assert.strictEqual(help.children[1].textContent, T.en.title_groups);
help.children[1].onclick({preventDefault(){}});
assert.strictEqual(activeTab, 'Groups');
"""
    assert "if(!fixedHelp && !isPlugin && s.enabled !== undefined)" in js
    result = subprocess.run([shutil.which("node"), "-"], input=with_page_helpers(script), capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


SKILLS_TABLE_CHECKS = r"""
Object.defineProperty(El.prototype, 'classList', {get(){ const el = this; return {contains: c => el.className.split(' ').includes(c),
  toggle(c){ const l = el.className.split(' ').filter(Boolean); el.className = (l.includes(c) ? l.filter(x => x !== c) : [...l, c]).join(' '); }}; }});
function t(){ return T[lang]; }
const shortAgent = a => a;
const skillsOpen = {'plug@m': true}, helpOpen = {};
let polling = true, lastState = null, activeTab = 'Skills';
const calls = [];
const toggle = (...a) => calls.push(['toggle', a[0], a[1]]);
const toggleSkill = (...a) => calls.push(['skill', a[0], a[1]]);
const linkSkill = (...a) => calls.push(['link', a[0], a[1]]);
const selectTab = () => {}, tick = () => {}, paintBody = () => {};
const renderSharingSetup = () => {}, renderSetupSave = () => {}, renderWorktrees = () => {};
const AGENTS = ['Claude Code', 'Codex'];
const sk = (name, extra = {}) => ({id: name, name, desc: 'd', agents: ['Claude Code'], issues: [], tokens: 10, ...extra});
const rows = [
  {name: 'plug@m', version: '1.0', enabled: true, section_state: {'Claude Code': 'all', Codex: 'none'}, modes: ['dev'], components: [],
   skills: [sk('ps', {manual_only: true, linkable: true, shared: true, missing: ['Codex']})]},
  {name: '', version: '', enabled: null, section_state: {}, modes: [], skills: [
    sk('on-one', {enabled: true, override: 'on', manual_only: false}),
    sk('man-one', {enabled: false, override: 'user-invocable-only', manual_only: false}),
    sk('off-one', {enabled: false, override: 'off', manual_only: false}),
    sk('name-one', {enabled: true, override: 'name-only', manual_only: false}),
    sk('cx', {fixed: 'codex-global', roots: ['Codex plugin openai'], agents: ['Codex'], desc: ''})]}];
const draw = (rs = rows, tk = {state: 'ok', encoding: 'x', skills: 6, measured: 6, total: 60}) => {
  const c = new El('div');
  renderSkillsTab(c, {rows: rs, agents: AGENTS, tokens: tk}, {panels: []});
  return c;
};
const trs = c => c.find(e => e.tag === 'tr');
const label = tr => tr.children[0].textContent;
let c = draw();
assert.strictEqual(c.className, 'skills-tab');
const table = c.find(e => e.tag === 'table')[0];
assert.strictEqual(table.find(e => e.tag === 'th').length, 5);
assert.deepStrictEqual(c.find(e => e.className === 'skt-grp').map(e => e.textContent.split('?')[0]),
  ['Plugins · 1', 'Standalone skills · 4', 'Codex plugin skills · 1 — cannot be changed here']);
// ? 말풍선: 공유 열 머리와 Codex 전역 묶음 행에 있다
const bubbles = c.find(e => e.className === 'tipb').map(e => e.textContent);
assert.deepStrictEqual(bubbles, [T.en.share_col_tip, T.en.fixed_codex_tip]);
assert.ok(table.find(e => e.tag === 'th').map(e => e.textContent)[4].startsWith(T.en.share_col));
// 칩 개수: 전체 6, 항상 1(on-one), 이름 칠 때만 3(ps 수동 전용·man-one·name-one), 제외 1, Codex 1
assert.deepStrictEqual(c.find(e => e.className === 'skt-chip' || e.className === 'skt-chip is-on').map(e => e.children[0].textContent), ['6', '1', '3', '1', '1']);
// 플러그인 행: 켬/끔 두 칸, 끔을 누르면 플러그인이 꺼진다
const plug = trs(c).find(tr => label(tr).includes('plug@m'));
const pseg = plug.find(e => e.className === 'skt-seg')[0];
assert.deepStrictEqual(pseg.children.map(b => b.textContent), ['On', 'Off']);
pseg.children[1].onclick({stopPropagation(){}});
assert.deepStrictEqual(calls.pop(), ['toggle', 'plug@m', false]);
// 개별 스킬: 세 칸, 직접 값을 정한다. name-only일 때만 네 번째 칸
const loose = n => trs(c).find(tr => label(tr).startsWith(n)).find(e => e.className === 'skt-seg')[0];
assert.deepStrictEqual(loose('on-one').children.map(b => b.textContent), ['Always', 'By name', 'Off']);
loose('on-one').children[1].onclick({stopPropagation(){}});
assert.deepStrictEqual(calls.pop(), ['skill', 'on-one', 'user-invocable-only']);
loose('off-one').children[0].onclick({stopPropagation(){}});
assert.deepStrictEqual(calls.pop(), ['skill', 'off-one', 'on']);
loose('man-one').children[2].onclick({stopPropagation(){}});
assert.deepStrictEqual(calls.pop(), ['skill', 'man-one', 'off']);
assert.deepStrictEqual(loose('name-one').children.map(b => b.textContent), ['Always', 'By name', 'Off', 'Name only']);
// 플러그인 스킬: 상태 컨트롤 없이 공유 스위치만. 켜진 스위치를 누르면 끈다
const ps = trs(c).find(tr => label(tr).startsWith('ps'));
assert.strictEqual(ps.find(e => e.className === 'skt-seg').length, 0);
const sw = ps.find(e => e.tag === 'button' && e.className.startsWith('skt-sw'))[0];
assert.strictEqual(sw.ariaChecked, 'true');
sw.onclick({stopPropagation(){}});
assert.deepStrictEqual(calls.pop(), ['link', 'ps', false]);
// Codex 전역 행: 점선 표시, 상태 컨트롤 없음
const cx = trs(c).find(tr => label(tr).startsWith('cx'));
assert.strictEqual(cx.find(e => e.className === 'skt-fixed')[0].textContent, T.en.fixed_codex_label);
assert.strictEqual(cx.find(e => e.className === 'skt-seg').length, 0);
// 필터: 제외만 남기면 off-one 하나, 플러그인·Codex 묶음은 사라진다
skillFilter = 'off'; c = draw();
assert.deepStrictEqual(c.find(e => e.className === 'skt-grp').map(e => e.textContent), ['Standalone skills · 1']);
skillFilter = 'codex'; c = draw();
assert.deepStrictEqual(c.find(e => e.className === 'skt-grp').map(e => e.textContent.split('?')[0]), [T.en.grp_codex(1)]);
skillFilter = 'all';
// 스킬이 없으면 표 대신 빈 상태
c = draw([]); assert.strictEqual(c.find(e => e.tag === 'table').length, 0);
assert.strictEqual(c.find(e => e.className === 'empty').length, 1);
lang = 'ko'; draw(); lang = 'en';
"""


def check_skills_table(js):
    """스킬 탭이 만드는 표(#52)를 최소 DOM 위에서 실제로 그린다."""
    head = WT_HARNESS.split("__T__")[0]
    table = re.search(r"const T = \{.*?\n\};", js, re.S).group(0)
    fns = (re.search(r"function tokTag.*?\nfunction renderTokens.*?\n}\n", js, re.S).group(0)
           + re.search(r"function fixedSkillHelp.*?\n}\n", js, re.S).group(0)
           + re.search(r"function skillSwitch\(s\)\{.*?\n\}", js, re.S).group(0)
           + js[js.index("let skillFilter"):js.index("function drawPanel")])
    script = head + table + "\nlet lang = 'en';\n" + fns + SKILLS_TABLE_CHECKS
    r = subprocess.run([shutil.which("node"), "-"], input=with_page_helpers(script), capture_output=True, text=True)
    assert r.returncode == 0, f"스킬 표 실행 검사 실패:\n{r.stderr}"


INSTRUCTIONS_TABLE_CHECKS = r"""
El.prototype.append = function(...n){ for(const x of n) this.appendChild(typeof x === 'string' ? document.createTextNode(x) : x); };
const shortAgent = a => a.replace(' CLI', '');
const baseName = p => (p || '').split('/').filter(Boolean).pop() || p;
const fmtTime = ts => 'T' + ts;
const helpOpen = {};
let polling = true, lastState = {}, redraws = 0;
const paintBody = () => { redraws++; };
const showContent = (path, box) => { box.opened = path; };
const PROJECT = '/proj';
const f = (name, o) => ({name, path: o.path || name, exists: true, size: 2048, mtime: 5, tool: '', related: [], scope: 'project', ...o});
const mk = () => ({
  project_dir: PROJECT, truncated: true,
  files: [
    f('~/.claude/PRINCIPLES.md', {scope: 'global'}),
    f('~/.claude/CLAUDE.md', {scope: 'global', tool: 'Claude Code', link: {kind: 'import', targets: [{path: '~/.claude/PRINCIPLES.md', ok: true}]}}),
    f('~/.codex/AGENTS.md', {scope: 'global', tool: 'Codex', related: ['~/docs/one.md'], link: {kind: 'symlink', target: '~/.claude/PRINCIPLES.md', ok: true}}),
    f('AGENTS.md', {tool: 'Codex · Cursor · Zed +', related: ['/a/1.md', '/a/2.md', '/a/3.md', '/a/4.md', '/a/5.md']}),
    f('CLAUDE.md', {tool: 'Claude Code', link: {kind: 'import', targets: [{path: 'AGENTS.md', ok: true}]}}),
    f('.cursor/rules', {tool: 'Cursor', exists: false, size: 0, mtime: 0}),
    f('.claude/settings.local.json', {tool: 'Claude Code', import_unconfirmed: true, claude_excluded: true}),
  ],
  agents: [{name: 'reviewer', desc: 'reviews PRs', path: '/p/.claude/agents/reviewer.md'}, {name: 'qa', desc: '', path: '/p/.claude/agents/qa.md'}],
});
const draw = (p = mk()) => { const c = new El('div'); renderInstructionsTab(c, p); return c; };
const trs = c => c.find(e => e.tag === 'tr' && !['ins-box', 'skt-help', 'skt-grp'].includes(e.className) && e.children[0].tag === 'td');
const cell = (tr, i) => tr.children[i];
const row = (c, text) => trs(c).find(tr => cell(tr, 0).textContent.includes(text));
const pad = (c, text) => { const d = row(c, text).find(e => e.className.startsWith('ins-path'))[0]; return d.style.paddingLeft || ''; };
const dots = tr => [tr.find(e => e.className === 'skt-a').map(e => e.textContent), tr.find(e => e.className === 'skt-a no').map(e => e.textContent)];

let c = draw();
// 열 머리와 묶음 행
assert.deepStrictEqual(c.find(e => e.tag === 'th').map(e => e.textContent), ['File', 'Read by', 'State', 'Size', 'Modified', '']);
assert.deepStrictEqual(c.find(e => e.className === 'skt-grp').map(e => e.textContent), ['Global', 'Project · proj', 'Subagents · 2 (.claude/agents)']);
// 칩 개수와 한 줄 안내 + 잘림 경고
assert.deepStrictEqual(c.find(e => e.tag === 'button' && e.className.startsWith('skt-chip')).map(e => e.textContent), ['All 7', 'Global 3', 'Project 4', 'Missing 1']);
const tip = c.find(e => e.className === 'ins-tip')[0];
assert(tip.textContent.startsWith(T.en.ins_order_label + T.en.ins_order) && tip.textContent.endsWith('⚠ ' + T.en.scan_truncated));
// 끌어온 문서 들여쓰기: 원본 0, 가리키는 파일 1단, 그 아래 관련 문서 2단
assert.strictEqual(pad(c, '~/.claude/PRINCIPLES.md'), '');
assert.strictEqual(pad(c, '~/.claude/CLAUDE.md'), '22px');
assert.strictEqual(pad(c, '~/.codex/AGENTS.md'), '22px');
assert.strictEqual(pad(c, '~/docs/one.md'), '44px');
assert.strictEqual(cell(trs(c).find(tr => cell(tr, 0).textContent === '└CLAUDE.md'), 0).find(e => e.className.startsWith('ins-path'))[0].style.paddingLeft, '22px');
assert(cell(row(c, '~/docs/one.md'), 0).textContent.startsWith('└'));
// 읽는 에이전트: 가리키는 파일의 에이전트가 더해지고, 주요 에이전트 중 못 읽는 쪽은 회색
assert.deepStrictEqual(dots(row(c, '~/.claude/PRINCIPLES.md')), [['Claude Code', 'Codex'], ['Cursor']]);
assert.deepStrictEqual(dots(trs(c).find(tr => cell(tr, 0).textContent === 'AGENTS.md')), [['Codex', 'Cursor', 'Zed', 'Claude Code'], []]);   // CLAUDE.md가 @로 가져오므로 Claude Code도 읽는다
assert.deepStrictEqual(dots(row(c, 'settings.local')), [['Claude Code'], ['Codex', 'Cursor']]);
assert.deepStrictEqual(dots(row(c, '.cursor/rules')), [[], ['Cursor']]);
// 상태: 읽음(녹) / 참조+연결 글자(회) / 없음(적)
const state = (cc, text) => { const el = cell(row(cc, text), 2).find(e => e.className.startsWith('ins-st'))[0]; return [el.className, el.textContent]; };
assert.deepStrictEqual(state(c, '~/.claude/PRINCIPLES.md'), ['ins-st ', 'Read']);
assert.deepStrictEqual(state(c, '~/.claude/CLAUDE.md'), ['ins-st ref', '@PRINCIPLES.md']);
assert.deepStrictEqual(state(c, '~/.codex/AGENTS.md'), ['ins-st ref', '→ PRINCIPLES.md']);
assert.deepStrictEqual(state(c, '.cursor/rules'), ['ins-st miss', 'Missing']);
assert.deepStrictEqual(state(c, 'settings.local'), ['ins-st ref', 'Referenced']);
assert(cell(row(c, 'settings.local'), 0).textContent.includes(T.en.claude_excluded) && cell(row(c, 'settings.local'), 0).textContent.includes(T.en.import_unconfirmed));
assert.deepStrictEqual([3, 4].map(i => cell(row(c, '~/.claude/PRINCIPLES.md'), i).textContent), ['2.0KB', 'T5']);
// 관련 문서 5개: 한 줄로 접힘, 펼치면 낱개 5줄
const fold = row(c, '/a/1.md');
assert(fold.textContent.includes('/a/1.md') && fold.textContent.includes(T.en.ins_rel_more(4)));
assert.strictEqual(trs(c).filter(tr => cell(tr, 0).textContent.includes('/a/')).length, 1);
cell(fold, 5).find(e => e.tag === 'button')[0].onclick({stopPropagation(){}});
assert.strictEqual(redraws, 1);
c = draw();
assert.strictEqual(trs(c).filter(tr => /\/a\/\d/.test(cell(tr, 0).textContent)).length, 5);
assert(row(c, T.en.ins_rel_all(5)));
insRelOpen[Object.keys(insRelOpen)[0]] = false;
// 없음 행: 만드는 방법 단추가 힌트 줄을 연다
c = draw();
const missRow = row(c, '.cursor/rules');
const hint = c.find(e => e.className === 'skt-help')[0];
assert.strictEqual(hint.style.display, 'none');
assert(hint.textContent.includes('Cursor') && hint.textContent.includes('.cursor/rules'));
cell(missRow, 5).find(e => e.tag === 'button')[0].onclick({stopPropagation(){}});
assert.strictEqual(helpOpen['ins:.cursor/rules'], true);
assert.strictEqual(draw().find(e => e.className === 'skt-help')[0].style.display, '');
// 행을 누르면 내용 줄이 열린다
row(c, '~/.claude/PRINCIPLES.md').onclick();
assert(c.find(e => e.className === 'content').some(b => b.opened === '~/.claude/PRINCIPLES.md'));
// 필터: 없음만 -> 없는 파일 한 줄, 서브에이전트 묶음 없음. 칩을 누르면 다시 그린다
const chipNone = c.find(e => e.tag === 'button' && e.className.startsWith('skt-chip'))[3];
chipNone.onclick(); assert.strictEqual(insFilter, 'none'); assert.strictEqual(redraws, 2);
c = draw();
assert.deepStrictEqual(c.find(e => e.className === 'skt-grp').map(e => e.textContent), ['Project · proj']);
assert.deepStrictEqual(trs(c).map(tr => cell(tr, 0).textContent), ['.cursor/rules']);
insFilter = 'global'; c = draw();
assert.deepStrictEqual(c.find(e => e.className === 'skt-grp').map(e => e.textContent), ['Global']);
insFilter = 'all';
// 서브에이전트가 없으면 표 밖에 안내
assert.strictEqual(draw({...mk(), agents: []}).find(e => e.className === 'empty')[0].textContent, T.en.no_subagents);
// ko에서도 키 누락 없이 그려진다
lang = 'ko'; c = draw();
assert.deepStrictEqual(c.find(e => e.className === 'skt-grp').map(e => e.textContent), ['전역', '프로젝트 · proj', '서브에이전트 · 2 (.claude/agents)']);
assert.strictEqual(state(c, '.cursor/rules')[1], '없음');
lang = 'en';
"""


def check_instructions_table(js):
    """지침 탭 표(#53): 열·묶음 행·칩 개수와 필터·들여쓰기·접힌 관련 문서·없음 행·한국어를 최소 DOM으로 그린다."""
    head = WT_HARNESS.split("__T__")[0]
    table = re.search(r"const T = \{.*?\n\};", js, re.S).group(0)
    fns = (re.search(r"function agentDot.*?\n}\n", js, re.S).group(0)
           + re.search(r"function sktRow.*?\n}\nfunction sktCell.*?\n}\n", js, re.S).group(0)
           + js[js.index("// ---- 지침 탭"):js.index("let stateRequest")])
    script = head + table + "\nlet lang = 'en'; const t = () => T[lang];\n" + fns + INSTRUCTIONS_TABLE_CHECKS
    r = subprocess.run([shutil.which("node"), "-"], input=with_page_helpers(script), capture_output=True, text=True)
    assert r.returncode == 0, f"지침 표 실행 검사 실패:\n{r.stderr}"


def check_instruction_sync(js):
    head = WT_HARNESS.split("__T__")[0]
    method = re.search(r"function renderInstructionSync.*?\n}\n", js, re.S).group(0)
    table = re.search(r"const T = \{.*?\n\};", js, re.S).group(0)
    script = head + table + method + """
const t = () => T.en;
let selectedProject = '/registered alias';
const canonical = '/a real project';
const panel = {project_dir: selectedProject, sync_project: canonical};
const target = new El('div');
let copied, displayed;
const navigator = {clipboard: {writeText: async value => { copied = value; }}};
const window = {prompt: (label, value) => { displayed = {label, value}; }};
(async () => {
  renderInstructionSync(target, {...panel, sync_project: null});
  assert.strictEqual(target.children.length, 0);
  renderInstructionSync(target, panel);
  const control = target.find(e => e.tag === 'button')[0];
  assert.strictEqual(control.textContent, T.en.instruction_sync_copy);
  selectedProject = '/a different selection';
  await control.onclick();
  assert.strictEqual(copied, undefined);
  selectedProject = panel.project_dir;
  await control.onclick();
  assert(copied.includes(JSON.stringify(canonical)) && !copied.includes(panel.project_dir));
  assert(copied.includes('wait for my approval') && copied.includes('new session'));
  assert.strictEqual(control.textContent, T.en.instruction_sync_copied);
  navigator.clipboard.writeText = async () => { throw new Error('unavailable'); };
  await control.onclick();
  assert.deepStrictEqual(displayed, {label: T.en.instruction_sync_copy, value: copied});
})().catch(e => { console.error(e); process.exitCode = 1; });
"""
    # 본문에는 복사 단추를 두지 않는다. 상단 막대가 같은 함수를 부른다(#53).
    assert "renderInstructionSync(actions, p);" not in js and "renderInstructionSync(slot, lastInstructions)" in js
    result = subprocess.run([shutil.which("node"), "-"], input=with_page_helpers(script), capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def check_group_follow_up(js):
    head = WT_HARNESS.split("__T__")[0]
    table = re.search(r"const T = \{.*?\n\};", js, re.S).group(0)
    setup = js[js.index("function openSkillSetup"):js.index("function renderSetupSave")]
    outcome = js[js.index("function renderGroupOutcome"):js.index("function overviewGroupState")]
    agent = js[js.index("function agentDot"):js.index("// 세그먼트 컨트롤")]
    script = head + table + setup + outcome + agent + """
const shortAgent = a => a.replace(' CLI','');
const assignSet = () => {};
El.prototype.append = function(...children){ children.forEach(c => this.appendChild(typeof c === 'string' ? document.createTextNode(c) : c)); };
El.prototype.prepend = function(child){ this.children.unshift(child); };
Object.defineProperty(El.prototype, 'childElementCount', {get(){ return this.children.length; }});
const t = () => T.en;
const TABS = ['Skills'];
let selectedProject = '/registered project', currentProjectDir = selectedProject;
let tab, copied, setupTarget;
const setupSharingOpen = new Set();
const selectTab = value => { tab = value; };
const requestAnimationFrame = () => {};
const renderInstructionSync = () => {};
const navigator = {clipboard: {writeText: async value => { copied = value; }}};
const skill = 'outline';
const origin = '/original outline folder';
const group = {name: 'Write', status: {definition: 'current', last_apply: 'completed', instructions: 'applied'}, disk_outcome: {
  Codex: {found: 1, expected: 1, missing: [], instructions: true},
  'Claude Code': {found: 0, expected: 1, missing: [skill], instructions: true}
}, setup_actions: {outline: {kind: 'share', source: origin}}};
const box = new El('div');
renderGroupOutcome(box, group, currentProjectDir);
const skillCounts = new El('div');
renderGroupOutcome(skillCounts, {...group, still_visible:{Codex:['outside']}, cells:{Codex:{exclude:'cmd'}},
  disk_outcome:{Codex:{found:2,expected:3,skills_found:1,skills_expected:1,missing:[],instructions:null}}}, currentProjectDir);
assert(skillCounts.textContent.includes('1/1') && skillCounts.textContent.includes('outside') && skillCounts.textContent.includes(T.en.group_state_cmd));
assert.strictEqual(box.find(e => e.textContent === T.en.disk_verify_copy).length, 0);
assert(box.find(e => e.className === 'gc-disk').length === 1 && box.find(e => e.textContent === T.en.group_reapply).length === 1);
const link = box.find(e => e.tag === 'button' && e.textContent === T.en.group_share_claude)[0];
selectedProject = '/another';
link.onclick();
assert(!setupTarget);
selectedProject = currentProjectDir;
link.onclick();
assert.deepStrictEqual([setupTarget.project, setupTarget.name, setupTarget.action.source], [currentProjectDir, skill, origin]);
assert.strictEqual(tab, 'Skills (who can see them)');
assert(setupSharingOpen.has(currentProjectDir));
const different = '/different outline folder';
const conflict = {kind: 'compare', source: origin, alternatives: [different]};
group.setup_actions.outline = conflict;
const conflictOutcome = new El('div');
renderGroupOutcome(conflictOutcome, group, currentProjectDir);
const compareButton = conflictOutcome.find(e => e.tag === 'button' && e.textContent === T.en.group_compare_sources)[0];
assert(compareButton);
compareButton.onclick();
assert(setupSharingOpen.has(JSON.stringify([currentProjectDir, skill])));
const comparison = new El('div');
const view = {project_dir: currentProjectDir, rows: []};
const instructions = {sync_project: currentProjectDir};
renderSharingSetup(comparison, view, instructions, [{name: group.name, setup_actions: {outline: conflict}}]);
assert.strictEqual(comparison.find(e => e.tag === 'details' && e.open).length, 2);
assert(comparison.textContent.includes(origin) && comparison.textContent.includes(different));
const resolved = new El('div');
renderSharingSetup(resolved, view, instructions, [{name: group.name, setup_actions: {}}]);
assert(!resolved.textContent.includes(different));
group.disk_outcome['Claude Code'] = {found: 1, expected: 1, missing: [], instructions: true};
const ready = new El('div');
renderGroupOutcome(ready, group, currentProjectDir);
const verify = ready.find(e => e.tag === 'button' && e.textContent === T.en.disk_verify_copy)[0];
group.status.instructions = 'conflict';
const conflictResult = new El('div');
renderGroupOutcome(conflictResult, group, currentProjectDir);
assert(!conflictResult.find(e => e.tag === 'button' && e.textContent === T.en.disk_verify_copy).length);
(async () => {
  await verify.onclick();
  assert(copied.includes(JSON.stringify(currentProjectDir)) && copied.includes(JSON.stringify(group.name)));
  assert(copied.includes('new Codex and Claude Code sessions'));
})().catch(e => { console.error(e); process.exitCode = 1; });
"""
    result = subprocess.run([shutil.which("node"), "-"], input=with_page_helpers(script), capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def check_groups_cards(js):
    """그룹 탭 카드 격자(#54): 격자·적용 카드 테두리·상태 알약·단추 구성·워크트리 메뉴·구성원 행·디스크 줄·점선 저장 카드."""
    head = WT_HARNESS.split("__T__")[0].replace('const alert = () => {}', 'let alerts = []; const alert = x => alerts.push(x)')
    table = re.search(r"const T = \{.*?\n\};", js, re.S).group(0)
    fns = (js[js.index("function setupActionButton"):js.index("function panelSub")]
           + js[js.index("function renderGroupOutcome"):js.index("function overviewGroupState")]
           + js[js.index("function agentDot"):js.index("function shareSwitch")]
           + js[js.index("let saveFormRequest"):js.index("function drawPanel")])
    script = head + table + fns + r"""
El.prototype.append = function(...children){ children.forEach(c => this.appendChild(c)); };
Object.defineProperty(El.prototype, 'firstChild', {get(){ return this.children[0]; }});
El.prototype.contains = function(n){ return n === this || this.find(c => c === n).length > 0; };
El.prototype.focus = function(){ focused = this; };
El.prototype.querySelector = function(sel){ return this.find(c => c.tag === sel)[0] || null; };
let focused, lang = 'en';
const t = () => T[lang];
const shortAgent = a => a.replace(' CLI','');
let selectedProject = '/p', currentProjectDir = '/p', savedSetup = null, tab = '', calls = [], editor = null;
const selectTab = v => { tab = v; };
let nextWorktreeResult = {ok:true};
const worktreeRequest = async (...a) => { calls.push(['worktree', ...a]); if(nextWorktreeResult instanceof Error) throw nextWorktreeResult; return nextWorktreeResult; };
const tick = async () => {};
const editGroup = (...a) => calls.push(['edit', ...a]);
const assignSet = (...a) => { if(!a[4] || confirm(a[4])) calls.push(['assign', ...a.slice(0, 1), a[2], a[3]]); };
const appendInstructionEditor = (c, name) => { editor = name; };
const setupSharingOpen = new Set();
const openSkillSetup = (...a) => calls.push(['setup', a[2]]);
const listeners = globalThis.__listeners;
globalThis.prompt = () => null;
const members = [{name: 'plug@x', kind: 'plugin', on: true, mode: 'always'},
  {name: 'outline', kind: 'skill', on: true, mode: 'always', source: '/a/outline'},
  {name: 'draft', kind: 'skill', on: false, mode: 'manual', source: '/b/draft'}];
const mkP = groups => ({title: 'Groups', project_dir: '/p', groups, all_plugins: ['plug@x', 'other@y'], all_skills: ['outline', 'draft', 'extra'],
  skill_choices: {outline: [{source: '/a/outline', label: '~/a'}, {source: '/c/outline', label: '~/c'}]}});
const mkD = (save = true) => ({panels: save ? [{files: [], sync_project: '/p'}] : []});
const sp = {worktrees: {can_apply: true, task_group: 'dev', rows: [{available: true}, {available: true}, {available: false}]}};
const cur = {name: 'dev', assigned: true, instructions: 'x', members, status: {definition: 'current', last_apply: 'completed', instructions: 'applied'},
  disk_outcome: {'Claude Code': {found: 3, expected: 3, missing: [], instructions: true}, Codex: {found: 2, expected: 3, missing: ['draft'], instructions: false}},
  setup_actions: {outline: {kind: 'compare', source: '/a/outline', alternatives: ['/c/outline']}}, codex_command: 'codex -c x',
  cells: {'Claude Code': {visible: 'auto', exclude: 'auto', manual: 'auto', plugin: 'auto'},
    Codex: {visible: 'missing', exclude: 'cmd', manual: 'unsupported', plugin: 'unsupported'},
    Antigravity: {visible: 'auto', exclude: 'unsupported', manual: 'unsupported', plugin: 'unsupported'}},
  still_visible: {Codex: ['a', 'b', 'c', 'd', 'e', 'f', 'g']}};
const stale = {name: 'video', assigned: false, members: [], status: null};
const saved = {name: 'misc', assigned: false, members: [], status: null};
savedSetup = {project: '/p', group: 'misc'};
const draw = (groups, d = mkD()) => { const c = new El('div'); renderGroupsTab(c, mkP(groups), d, sp); return c; };
const texts = (c, tag) => c.find(e => e.tag === tag).map(e => e.textContent);
const cards = c => c.find(e => e.tag === 'section');
const named = (c, n) => cards(c).find(x => x.ariaLabel === n);
const byText = (c, s) => c.find(e => e.tag === 'button' && e.textContent === s)[0];
const btnTexts = card => card.find(e => e.className === 'gc-btns')[0].find(e => e.tag === 'button' && e.className.startsWith('gc-b')).map(b => b.textContent);

let c = draw([cur, stale, saved]);
// 머리 줄·안내·격자·점선 카드
assert.strictEqual(texts(c, 'h1')[0], T.en.title_groups);
assert(byText(c, T.en.group_snapshot) && byText(c, T.en.new_group).className.includes(' p'));
assert.strictEqual(c.find(e => e.className === 'gc-lead')[0].textContent, T.en.groups_guide);
assert.strictEqual(c.find(e => e.className === 'gc-grid').length, 1);
assert.strictEqual(cards(c).length, 3);
assert.strictEqual(c.find(e => e.className === 'gc-new').length, 1);
// 적용 중인 카드만 링 + 알약
assert.deepStrictEqual(cards(c).map(x => x.ariaLabel + '|' + x.className), ['dev|gc cur', 'misc|gc', 'video|gc']);   // 적용 중 > 방금 저장 > 나머지
const pill = card => card.find(e => e.className.startsWith('gc-pill'))[0];
assert.strictEqual(pill(named(c, 'dev')).textContent, T.en.group_applied_here);
assert.strictEqual(pill(named(c, 'misc')).textContent, T.en.setup_saved);
assert.strictEqual(pill(named(c, 'video')), undefined);
// 단추 구성: 적용 중 = 지침 편집·적용 해제·워크트리, 아니면 적용(1차)
assert.deepStrictEqual(btnTexts(named(c, 'dev')), [T.en.group_edit_instructions, T.en.agy_plugins_edit, T.en.codex_plugins_edit, T.en.set_clear, T.en.group_worktrees_btn(2)]);
assert.deepStrictEqual(btnTexts(named(c, 'video')), [T.en.group_edit_instructions, T.en.agy_plugins_edit, T.en.codex_plugins_edit, T.en.set_apply, T.en.group_worktrees_btn(2)]);
assert(byText(named(c, 'video'), T.en.set_apply).className.includes(' p'));
// 상태 알약 변형
for(const [status, key] of [[{definition: 'stale', instructions: 'applied'}, 'group_pill_stale'], [{definition: 'unknown'}, 'group_definition_unknown'],
    [{definition: 'current', instructions: 'pending'}, 'group_instructions_pending'], [{definition: 'stale', instructions: 'conflict'}, 'group_instructions_conflict']]){
  const card = cards(draw([{...cur, status}]))[0];
  assert.strictEqual(pill(card).textContent, T.en[key], key);
}
// 워크트리 메뉴: 처음엔 닫힘, 열면 항목 둘, 바깥 클릭·Escape로 닫힘, 항목은 repo 범위 handler 호출
const card0 = named(c, 'dev');
const trigger = byText(card0, T.en.group_worktrees_btn(2));
const menu = card0.find(e => e.className === 'gc-menu')[0];
assert.strictEqual(menu.hidden, true);
trigger.onclick(); assert.strictEqual(menu.hidden, false); assert.strictEqual(trigger.ariaExpanded, 'true');
assert.deepStrictEqual(menu.children.map(b => b.textContent), [T.en.group_repo_apply(2), T.en.group_repo_clear(2), T.en.group_auto_label, '', T.en.group_auto_reopen]);
assert.strictEqual(menu.children[2].disabled, false);
assert.strictEqual(menu.children[2].ariaChecked, 'false');
listeners.click({target: menu.children[0]}); assert.strictEqual(menu.hidden, false);
listeners.click({target: new El('div')}); assert.strictEqual(menu.hidden, true);
trigger.onclick(); listeners.keydown({key: 'Escape'}); assert.strictEqual(menu.hidden, true); assert.strictEqual(focused, trigger);
trigger.onclick(); menu.children[0].onclick();
assert.deepStrictEqual(calls.pop(), ['assign', 'dev', 'repo', undefined]); assert.strictEqual(menu.hidden, true);
trigger.onclick(); menu.children[1].onclick();
assert.deepStrictEqual(calls.pop(), ['assign', '', 'repo', 'dev']);   // 해제는 카드의 그룹 이름을 같이 보낸다
globalThis.__confirm = false; trigger.onclick(); menu.children[0].onclick(); assert.strictEqual(calls.length, 0); globalThis.__confirm = true;
// 다른 그룹은 해제 항목이 꺼진다
const other = named(c, 'video').find(e => e.className === 'gc-menu')[0];
assert.strictEqual(other.children[1].disabled, true);
assert.strictEqual(other.children[2].disabled, true);
assert(other.textContent.includes(T.en.group_auto_unavailable));
// 갱신으로 다시 그려도 열린 메뉴는 열린 채
trigger.onclick();
assert.strictEqual(cards(draw([cur]))[0].find(e => e.className === 'gc-menu')[0].hidden, false);
listeners.click({target: new El('div')});
// 적용 해제 / 적용 / 편집
byText(card0, T.en.set_clear).onclick(); assert.deepStrictEqual(calls.pop(), ['assign', '', undefined, undefined]);
byText(named(c, 'video'), T.en.set_apply).onclick(); assert.deepStrictEqual(calls.pop(), ['assign', 'video', undefined, undefined]);
byText(card0, T.en.group_edit_instructions).onclick(); assert.strictEqual(editor, 'dev');
// 구성원 행: 점 + 이름 + 종류 칩 + 항상/이름 칠 때만/제외 분절 컨트롤
const rows = card0.find(e => e.className === 'gc-m');
assert.strictEqual(rows.length, 3);
const segs = r => r.find(e => e.className === 'skt-seg').length;
assert.deepStrictEqual(rows.map(segs), [1, 1, 1]);
assert.deepStrictEqual(rows[0].find(e => e.className === 'gc-k').map(e => e.textContent), [T.en.kind_plugin]);
const pluginSeg = rows[0].find(e => e.className === 'skt-seg')[0];
assert.deepStrictEqual(pluginSeg.children.map(b => b.textContent), [T.en.on, T.en.off]);
pluginSeg.children[1].onclick({stopPropagation(){}}); assert.deepStrictEqual(calls.pop(), ['edit', 'exclude', 'dev', 'plug@x', 'plugin']);
const seg = rows[2].find(e => e.className === 'skt-seg')[0];
assert.deepStrictEqual(seg.children.map(b => b.textContent), [T.en.on, T.en.manual, T.en.off]);
// 이름 호출 전용 SKILL.md: 「항상」은 못 고르고 「이름 칠 때만」이 선택돼 보인다. 플러그인 스킬을 다시 담을 때는 always를 보낸다
const locked = draw([{...cur, members: [{name: 'm', kind: 'skill', mode: 'always', manual_only: true},
  {name: 'p', kind: 'skill', mode: 'exclude', plugin_skill: true, manual_only: true}]}]).find(e => e.className === 'skt-seg');
assert.deepStrictEqual(locked.map(s => s.children.map(b => b.ariaPressed)), [['false', 'true', 'false'], ['false', 'false', 'true']]);
assert(locked[0].children[0].disabled);
assert.strictEqual(locked[1].children[2].title, T.en.member_plugin_skill_off_tip); assert(!locked[0].children[2].title);
locked[1].children[1].onclick({stopPropagation(){}}); assert.deepStrictEqual(calls.pop(), ['edit', 'always', 'dev', 'p', 'skill']);
assert.strictEqual(seg.children[1].ariaPressed, 'true');
seg.children[0].onclick({stopPropagation(){}}); assert.deepStrictEqual(calls.pop(), ['edit', 'always', 'dev', 'draft', 'skill']);
rows[2].find(e => e.className === 'gc-x')[0].onclick(); assert.deepStrictEqual(calls.pop(), ['edit', 'remove', 'dev', 'draft', 'skill']);
// 출처가 둘이면 출처 이름과 「비교」
const cmp = rows[1].find(e => e.tag === 'button' && e.textContent === T.en.group_compare_short)[0];
assert(cmp && rows[1].find(e => e.className === 'gc-src')[0].textContent === '~/a');
cmp.onclick(); assert.deepStrictEqual(calls.pop(), ['setup', 'outline']);
assert.strictEqual(rows[2].find(e => e.textContent === T.en.group_compare_short).length, 0);
// 추가 대화상자는 단추로 열며 비어 있는 그룹 안내와 계속 읽는 스킬 줄은 유지한다.
const add = card0.find(e => e.tag === 'button' && e.className === 'gc-add')[0];
assert.strictEqual(add.textContent, T.en.add_member_ph);
assert.strictEqual(typeof add.onclick, 'function');
assert(card0.textContent.includes(T.en.group_still_visible) && card0.textContent.includes(T.en.group_more(2)));
assert(named(c, 'video').textContent.includes(T.en.group_empty_note));
// 플러그인 속 스킬: 접힌 채 요약, 펼침은 다시 그려도 유지, 스킬마다 세 칸, 나눠 켜면 안내. 플러그인 밖 스킬은 「제외」로 나열
const plugin = {name: 'mp@x', kind: 'plugin', mode: 'always', on: true, split: true, parts: ['hooks', 'mcp'],
  skills: [{name: 'tdd', mode: 'manual'}, {name: 'review', mode: 'exclude'}, {name: 'locked', mode: 'always', manual_only: true}]};
const drawSplit = () => { const c = new El('div'); renderGroupsTab(c, {...mkP([{...cur, members: [plugin]}]), loose_skills: [{name: 'free'}, {name: 'locked2', manual_only: true}]}, mkD(), sp); return c; };
let split = drawSplit();
const folds = c => c.find(e => e.className === 'gc-fold');
const subs = c => c.find(e => e.className === 'gc-sub');
assert.deepStrictEqual(subs(split).map(e => e.hidden), [true, true]);
assert(split.textContent.includes(`${T.en.manual} 1 · ${T.en.off} 1`));
assert(split.textContent.includes(T.en.group_split_note('mp') + ' ' + T.en.group_split_parts('hooks, mcp')));
folds(split)[0].onclick(); assert.strictEqual(subs(split)[0].hidden, false);
split = drawSplit(); assert.deepStrictEqual(subs(split).map(e => e.hidden), [false, true]);
const skillSegs = subs(split)[0].find(e => e.className === 'skt-seg');
assert.deepStrictEqual(skillSegs.map(s => s.children.map(b => b.ariaPressed)), [['false', 'true', 'false'], ['false', 'false', 'true'], ['false', 'true', 'false']]);
assert(skillSegs[2].children[0].disabled);
skillSegs[0].children[2].onclick({stopPropagation(){}});
assert.deepStrictEqual(calls.pop(), ['edit', 'exclude', 'dev', 'tdd', 'skill', undefined, undefined, 'mp@x']);
const looseSegs = subs(split)[1].find(e => e.className === 'skt-seg');
assert.deepStrictEqual(looseSegs.map(s => s.children.map(b => b.ariaPressed)), [['false', 'false', 'true'], ['false', 'false', 'true']]);
looseSegs[0].children[0].onclick({stopPropagation(){}}); assert.deepStrictEqual(calls.pop(), ['edit', 'add', 'dev', 'free', 'skill', undefined]);
assert(groupConfirm({name: 'dev', members: [plugin]}, '/p').includes('Skills only: mp@x (2)'));
// 2차 사용성 관찰: 스킬별 선택은 플러그인 목록과 구분해 보여 준다.
const confirmSkills = groupConfirm({name:'review',confirm_excluded_skills:['other'],members:[
  {kind:'skill',name:'review-helper',mode:'always'}, {kind:'skill',name:'call-me',mode:'manual'},
  {kind:'skill',name:'disabled',mode:'exclude'}]}, '/p');
assert(confirmSkills.includes('Enabled plugins: -') && confirmSkills.includes('Always: review-helper') && confirmSkills.includes('By name: call-me') && confirmSkills.includes('Off: other, disabled'));
assert(groupConfirm({name:'review',confirm_claude_managed:false,members:[]},'/p').includes(T.en.confirm_claude_unmanaged));
assert(confirmSkills.includes('1/2') && T.en.unassign_confirm('review','/p').includes('1/2') && T.en.agy_preview_title.includes('2/2'));
// 없어진 구성원·스킬 설정은 「없어짐」으로 보이고, 구성원은 세 칸 없이 빼기만 남는다
const gone = [{name: 'old@x', kind: 'plugin', mode: 'always', on: false, missing: true, skills: []},
  {name: 'ghost', kind: 'skill', mode: 'always', on: false, missing: true}];
const goneCard = cards(draw([{...cur, members: gone}]))[0];
assert.deepStrictEqual(goneCard.find(e => e.className === 'gc-m').map(r => r.find(e => e.className === 'gc-miss').length), [1, 1]);
assert.strictEqual(goneCard.find(e => e.className === 'skt-seg').length, 0);
assert(goneCard.find(e => e.className === 'gc-x').length === 2 && groupConfirm({name: 'dev', members: gone}, '/p').includes('0 skill') && groupConfirm({name: 'dev', members: gone}, '/p').includes(T.en.assign_confirm_gone('old@x, ghost')));
assert(groupConfirm({name: 'dev', members: [{...plugin, skills: [...plugin.skills, {name: 'removed', mode: 'manual', missing: true}]}]}, '/p').includes('Skills only: mp@x (2)'));
assert(cards(draw([{...cur, split_blocked: true}]))[0].textContent.includes(T.en.group_split_blocked));
assert(cards(draw([{...cur, override_drift: [{name: 'tdd', expected: 'manual', actual: 'exclude'}]}]))[0].textContent.includes(T.en.group_drift_line('tdd', T.en.off, T.en.manual)));
plugin.skills.push({name: 'code-review', mode: 'always', manual_only: false, alias: 'mp-code-review'});
assert(drawSplit().textContent.includes(T.en.group_alias('mp-code-review')));
plugin.skills.pop();
// 같은 plugin 행에 사라진 스킬 설정이 있으면 펼친 목록에 보인다
plugin.skills.push({name: 'removed', mode: 'manual', manual_only: false, missing: true});
assert.strictEqual(subs(drawSplit())[0].find(e => e.className === 'gc-miss').length, 1);
// 디스크 줄: 에이전트별 x/y, 누락, 다시 적용·Codex 명령 복사, 확인 요청문은 일치할 때만
const disk = card0.find(e => e.className === 'gc-disk')[0];
assert(disk.textContent.includes('Claude Code 3/3') && disk.textContent.includes('Codex 2/3') && disk.textContent.includes('draft'));
assert(byText(disk, T.en.group_reapply) && byText(disk, T.en.group_codex_copy) && !byText(disk, T.en.disk_verify_copy));
assert.strictEqual(named(c, 'video').find(e => e.className === 'gc-disk').length, 0);
// 카드의 에이전트별 줄: 칸 상태는 서버가 정해 보낸 값 그대로 문구가 된다. 기대 문구는 사용자가 겪는 결과에서 만들었다:
// 파일이 없어졌는데 「자동 적용」이면 거짓이고, 조치할 것이 없으면 「이미 충족」, 대상이 없으면 「대상 없음」, Agent HUD 가 안 쓰는 칸은 「HUD에서 미적용」이다.
const cell = (card, agent) => card.find(e => e.tag === 'div' && e.textContent.startsWith(agent + ' — '))[0].textContent;
const T_ = T.en, row_ = (v, x, m, p) => `${T_.group_cell_visible} ${v} · ${T_.group_cell_exclude} ${x} · ${T_.group_cell_manual} ${m} · ${T_.group_cell_plugin} ${p}`;
const S_ = k => T_['group_state_' + k];
assert.strictEqual(cell(card0, 'Claude Code'), 'Claude Code — ' + row_(S_('auto'), S_('auto'), S_('auto'), S_('auto')));
assert.strictEqual(cell(card0, 'Codex'), 'Codex — ' + row_(S_('missing'), S_('cmd'), S_('unsupported'), S_('unsupported')));   // 누락을 「자동 적용」으로 덮지 않는다
assert.strictEqual(cell(card0, 'Antigravity'), 'Antigravity — ' + row_(S_('auto'), S_('unsupported'), S_('unsupported'), S_('unsupported')) + ` (${T_.agy_inline_basis})`);
assert(card0.textContent.includes(T_.group_agents_basis), 'agy 근거 범위와 「HUD에서 미적용」의 뜻을 카드 본문에 적는다');
const cellsOf = over => ({...cur.cells, ...over});
const mixed = cards(draw([{...cur, cells: cellsOf({
  'Claude Code': {visible: 'unmanaged', exclude: 'unmanaged', manual: 'none', plugin: 'unmanaged'},
  Codex: {visible: 'auto', exclude: 'done', manual: 'unsupported', plugin: 'unsupported'},
  Antigravity: {visible: 'cmd', exclude: 'unsupported', manual: 'unsupported', plugin: 'unsupported'}})}]))[0];
assert.strictEqual(cell(mixed, 'Claude Code'), 'Claude Code — ' + row_(S_('unmanaged'), S_('unmanaged'), S_('none'), S_('unmanaged')));
assert.strictEqual(cell(mixed, 'Codex'), 'Codex — ' + row_(S_('auto'), S_('done'), S_('unsupported'), S_('unsupported')));
assert.strictEqual(cell(mixed, 'Antigravity'), 'Antigravity — ' + row_(S_('cmd'), S_('unsupported'), S_('unsupported'), S_('unsupported')) + ` (${T_.agy_inline_basis})`);
const unknownBuiltin = cards(draw([{...cur, cells: cellsOf({Codex:{visible:'auto',exclude:'none',bundled:'unknown',manual:'unsupported',plugin:'unmanaged'}})}]))[0];
assert(cell(unknownBuiltin, 'Codex').includes(T_.codex_builtin_unknown_help));
const agyCard = cards(draw([{...cur, codex_command: '', agy_command: 'cd /p && agy --add-dir /a', disk_outcome: {...cur.disk_outcome, Antigravity: {found: 0, expected: 1, missing: [], needs_dir: ['outline'], add_dirs: ['/a'], instructions: true}}}]))[0];
assert(!byText(card0, T_.group_agy_copy) && byText(agyCard, T_.group_agy_copy), 'agy 명령 단추는 명령이 있을 때만');
const okCard = cards(draw([{...cur, disk_outcome: {'Claude Code': {found: 3, expected: 3, missing: [], instructions: true}}, codex_command: ''}]))[0];
// 확인 요청문은 Codex·Claude Code 만 다루므로, agy 의 지침 없음·실행 명령 필요가 막지 않는다
const agyOnly = cards(draw([{...cur, codex_command: '', disk_outcome: {'Claude Code': {found: 3, expected: 3, missing: [], instructions: true},
  Codex: {found: 3, expected: 3, missing: [], instructions: true},
  Antigravity: {found: 0, expected: 1, missing: [], needs_dir: ['outline'], add_dirs: ['/a'], instructions: false}}}]))[0];
assert(byText(agyOnly, T.en.disk_verify_copy), 'agy 항목 하나가 Claude·Codex 확인 요청문을 없앴다');
assert(byText(okCard, T.en.disk_verify_copy) && !byText(okCard, T.en.group_codex_copy));
// 저장 단추 둘은 같은 동작: 스킬 탭으로 보내고 폼을 열도록 요청한다
for(const b of [byText(c, T.en.group_snapshot), byText(c.find(e => e.className === 'gc-new')[0], T.en.group_save_now)]){
  saveFormRequest = ''; tab = ''; b.onclick();
  assert.strictEqual(saveFormRequest, '/p'); assert.strictEqual(tab, 'Skills (who can see them)');
}
// 저장 폼이 없는 폴더에서는 단추와 점선 카드가 없다. 그룹이 없으면 빈 상태 문구
const nosave = draw([], mkD(false));
assert(!byText(nosave, T.en.group_snapshot) && nosave.find(e => e.className === 'gc-new').length === 0);
assert.strictEqual(nosave.find(e => e.className === 'empty').length, 1);
// ko에서도 키 누락 없이 그려진다
lang = 'ko'; c = draw([cur, stale, saved]);
assert(c.textContent.includes(T.ko.groups_guide) && byText(c, T.ko.group_save_now));
assert.strictEqual(pill(named(c, 'dev')).textContent, '이 프로젝트에 적용 중');
assert(byText(c, '지금 스위치를 그룹으로 저장') && byText(c, '워크트리 2곳에 ▾'));
(async () => {
  lang = 'en'; const box = groupWorktreeMenu(mkP([]), cur, 2, {...sp.worktrees, group_auto:false});
  const toggle = box.find(e => e.role === 'menuitemcheckbox')[0]; await toggle.onclick();
  assert.deepStrictEqual(calls.pop(), ['worktree', 'group_auto', '/p', {enabled:true}]);
  const boxOn = groupWorktreeMenu(mkP([]), cur, 2, {...sp.worktrees, group_auto:true});
  const on = boxOn.find(e => e.role === 'menuitemcheckbox')[0]; assert.strictEqual(on.ariaChecked, 'true');
  assert(boxOn.textContent.includes(T.en.group_auto_help)); await on.onclick();
  assert.deepStrictEqual(calls.pop(), ['worktree', 'group_auto', '/p', {enabled:false}]);
  for(const [raw, expected] of [['no group assigned',T.en.group_auto_unavailable], ['select a repository checkout root',T.en.group_auto_root_error], ['could not read worktree list',T.en.group_auto_list_error], ['other internal error',T.en.group_auto_error]]){
    const failureBox = groupWorktreeMenu(mkP([]), cur, 2, {...sp.worktrees, group_auto:false});
    failureBox.find(e=>e.className==='gc-b')[0].onclick();
    nextWorktreeResult = {ok:false,error:raw};
    const button = failureBox.find(e=>e.role==='menuitemcheckbox')[0]; await button.onclick(); calls.pop();
    const line = failureBox.find(e=>e.role==='alert')[0];
    assert.strictEqual(line.textContent, expected); assert.strictEqual(line.title,raw);
    assert(!line.hidden && !button.disabled && !failureBox.find(e=>e.className==='gc-menu')[0].hidden);
    assert.deepStrictEqual(alerts, []); closeGroupMenu();
  }
  const thrownBox = groupWorktreeMenu(mkP([]), cur, 2, {...sp.worktrees, group_auto:false});
  thrownBox.find(e=>e.className==='gc-b')[0].onclick(); nextWorktreeResult = new Error('network');
  const thrownButton = thrownBox.find(e=>e.role==='menuitemcheckbox')[0]; await thrownButton.onclick(); calls.pop();
  assert.strictEqual(thrownBox.find(e=>e.role==='alert')[0].textContent,T.en.group_auto_error);
  assert(!thrownButton.disabled && !thrownBox.find(e=>e.className==='gc-menu')[0].hidden && !alerts.length);
})().catch(e => { console.error(e); process.exit(1); });
"""
    result = subprocess.run([shutil.which("node"), "-"], input=with_page_helpers(script), capture_output=True, text=True)
    assert result.returncode == 0, f"그룹 카드 검사 실패:\n{result.stderr}"


def check_overview(js):
    head = WT_HARNESS.split("__T__")[0]
    table = re.search(r"const T = \{.*?\n\};", js, re.S).group(0)
    tabs = js[js.index("const TITLE_MAP"):js.index("function selectTab")]
    overview = js[js.index("function skillStateOf"):js.index("function agentDot")]
    overview += js[js.index("function gcEl"):js.index("// 상태 알약")]
    overview += js[js.index("function overviewGroupState"):js.index("// ---- 스킬 탭")]
    script = head + table + """
let requested, saved;
const location = {get search(){ return requested || ''; }};
const localStorage = {getItem: () => saved};
function firstTab(){
""" + tabs + """
  return activeTab;
}
assert.strictEqual(firstTab(), 'Activity');
saved = 'Activity';
assert.strictEqual(firstTab(), 'Activity');
saved = 'Groups';
assert.strictEqual(firstTab(), 'Groups');
requested = '?tab=Activity';
assert.strictEqual(firstTab(), 'Activity');
requested = '?tab=Overview';
assert.strictEqual(firstTab(), 'Activity');
let currentProjectDir = '/p', selectedProject = currentProjectDir;
let target, lang = 'en', insFilter = 'all', applied, setup;
const t = () => T[lang];
const baseName = path => path.split('/').pop();
const selectTab = value => { target = value; };
const renderHeadline = () => {}, fmtTime = ts => 'T' + ts;
const assignSet = (...args) => { applied = args; };
const openSkillSetup = (...args) => { setup = args; };
const skillSwitch = s => ({st: s.st});
El.prototype.append = function(...children){ children.forEach(c => this.appendChild(typeof c === 'string' ? document.createTextNode(c) : c)); };
El.prototype.prepend = function(...children){ this.children.unshift(...children); };
El.prototype.replaceChildren = function(){ this.children = []; };
El.prototype.setAttribute = function(){};
El.prototype.querySelector = () => null;
""" + overview + """
const status = {definition: 'current', last_apply: 'completed'};
const group = {name: 'Dev', assigned: true, status, codex_command: 'codex go',
  members: [{kind: 'plugin'}, {kind: 'plugin'}, {kind: 'skill'}]};
const panel = {assigned: 'Dev', groups: [group]};
assert.strictEqual(overviewGroupState({assigned: '', groups: []}), 'overview_no_group');
assert.strictEqual(overviewGroupState({assigned: 'missing', groups: []}), 'group_definition_unknown');
assert.strictEqual(overviewGroupState(panel), 'overview_group_applied');
group.disk_outcome = {Codex: {missing: ['outline'], instructions: true}};
assert.strictEqual(overviewGroupState(panel), 'disk_missing');
// 기존에 적용된 그룹이 바깥을 가리키는 링크만 있으면(agy 의 needs_dir) 개요도 「적용됨」이 아니라 실행 명령 필요를 보인다
group.disk_outcome = {Antigravity: {missing: [], needs_dir: ['outline'], instructions: true}};
assert.strictEqual(overviewGroupState(panel), 'overview_group_cmd');
// AGENTS.override.md 프로젝트에서 agy 지침만 안 닿는 것은 다시 적용해도 안 고쳐지므로 개요를 붉게 하지 않는다
group.disk_outcome = {Antigravity: {missing: [], needs_dir: [], instructions: false}};
assert.strictEqual(overviewGroupState(panel), 'overview_group_applied');
delete group.disk_outcome;
status.definition = 'stale';
assert.strictEqual(overviewGroupState(panel), 'group_definition_stale');
status.last_apply = 'partial';
assert.strictEqual(overviewGroupState(panel), 'overview_group_partial');
status.definition = 'current'; status.last_apply = 'completed';

const skills = {title: 'Skills (who can see them)', project_dir: '/p',
  link_dirs: [{dir: '.claude/skills', on: true}, {dir: '.agents/skills', on: false}],
  rows: [{enabled: true, skills: [{}, {manual_only: true}]}, {enabled: false, skills: [{}]},
         {enabled: null, skills: [{fixed: 'codex-global'}, {enabled: true, st: 'name_only'}, {enabled: true, st: 'on'}]}]};
const instr = {project_dir: '/p', files: [{name: 'CLAUDE.md', exists: true, path: '/p/CLAUDE.md', related: ['a', 'b']},
  {name: 'AGENTS.md', exists: false, path: '/p/AGENTS.md'}, {name: 'x', exists: false, path: '/Users/me/.cursor/rules'}]};
const sp = {load: {'Claude Code': {tokens: 12238}, Codex: {tokens: 17783}},
  worktrees: {can_apply: true, rows: [{path: '/p', branch: 'main', available: true}, {path: '/q', available: true}]}};
const d = {panels: [skills, instr]};
const activity = {registered: true, project_dir: '/p', providers: {claude: 'Claude Code', codex: 'Codex', cursor: 'Cursor'},
  enabled: ['claude', 'codex'], commands: {cursor: {enable: 'ENABLE-CMD'}, claude: {disable: 'x'}, codex: {disable: 'y'}},
  sessions: [{provider: 'claude', state: 'tool_started', tool_kind: 'edit', children: 2, tools: 1, at: 100}],
  timeline: [1, 2, 3].map(n => ({provider: 'claude', kind: 'skill_invoked', subject: 'S' + n, at: n}))};
const draw = (act = activity, g = panel, spx = sp, dx = d) => {
  const view = new El('div'); renderOverview(view, act, g, overviewModel(dx, act, g, spx)); return view;
};
const link = (v, text) => v.find(e => e.tag === 'a' && e.textContent === text)[0];
const btn = (v, text) => v.find(e => e.tag === 'button' && e.textContent === text)[0];
const tiles = v => v.find(e => e.className === 'ov-st').map(e => e.textContent);
const agent = (v, id) => v.find(e => e.dataset.agent === id)[0];
const todos = v => v.find(e => e.className.startsWith('ov-todo'));

let v = draw();
assert(v.find(e => e.tag === 'h2')[0].textContent === 'p' && v.textContent.includes('/p') && v.textContent.includes('branch main'));
assert.strictEqual(v.className, 'ov-page');   // 바깥 카드 없음
assert.strictEqual(v.find(e => e.className === 'ov-path')[0].title, '/p');
let ts = tiles(v);
assert.strictEqual(ts.length, 4);
assert(ts[0].includes('Dev') && ts[0].includes('Plugins 2 · Skills 1'), ts[0]);
assert(ts[1].includes('about 12,238 tokens') && ts[1].includes('Claude Code basis · Codex about 17,783'), ts[1]);
// 켜짐 2 / 전체 6, 이름 칠 때만 2, 제외 1
assert(ts[2].includes('2 / 6') && ts[2].includes('Name only 2 · Excluded 1'), ts[2]);
assert(ts[3].includes('1 + 2 related') && ts[3].includes('Missing 2'), ts[3]);
link(v, 'View groups').onclick(); assert.strictEqual(target, 'Groups');
link(v, 'View skills').onclick(); assert.strictEqual(target, 'Skills (who can see them)');
link(v, 'View instructions').onclick(); assert.strictEqual(target, 'Instructions & agents (read-only)');
// 적용 단추: 그룹이 적용돼 있고 워크트리가 있을 때만. 옛 그룹 상태 단추는 없다
const apply = btn(v, 'Apply “Dev” to 2 worktrees');
apply.onclick(); assert.deepStrictEqual([applied[0], applied[2]], ['Dev', 'repo']);
assert(!btn(v, 'Groups · Dev · Applied ›'));
assert.strictEqual(btn(draw(activity, {assigned: '', groups: []}), 'Apply “Dev” to 2 worktrees'), undefined);
assert.strictEqual(btn(draw(activity, panel, {...sp, worktrees: {...sp.worktrees, can_apply: false}}), 'Apply “Dev” to 2 worktrees'), undefined);
status.definition = 'stale';
assert(tiles(draw())[0].includes(T.en.group_definition_stale));
status.definition = 'current';
// 에이전트 행: 연결됨(작업 중 / 대기)과 연결 안 됨
const claude = agent(v, 'claude'), codex = agent(v, 'codex'), cursor = agent(v, 'cursor');
assert(claude.textContent.includes('Working') && claude.textContent.includes('Running a tool · Edit · 2 subagents') && claude.textContent.includes('T100'), claude.textContent);
assert(btn(claude, 'Connection') && codex.textContent.includes('Idle') && codex.textContent.includes('No activity yet'), codex.textContent);
assert(cursor.textContent.includes('Not connected') && cursor.textContent.includes('Disconnected') && btn(cursor, 'Connect'));
assert.strictEqual(v.find(e => e.className === 'ov-ex').length, 0);
btn(cursor, 'Connect').onclick();
const ex = v.find(e => e.className === 'ov-ex')[0];
assert(ex.textContent.includes('ENABLE-CMD') && ex.textContent.includes('Setup guide'));
openActivityConnection = null;
const liveRoot = new El('div'), onboarding = {project:'/p', agents:[{id:'codex', hook:'installed'}]};
renderActivity(liveRoot, activity, onboarding); btn(agent(liveRoot, 'codex'), 'Connection').onclick();
assert(liveRoot.textContent.includes(T.en.ob_codex_trust));
openActivityConnection = null; renderActivity(liveRoot, activity, {...onboarding, project:'/other'});
btn(agent(liveRoot, 'codex'), 'Connection').onclick(); assert(!liveRoot.textContent.includes(T.en.ob_codex_trust));
openActivityConnection = null;
// 최근 이벤트는 한 줄, 3개 넘게 있으면 펼치기
assert(v.textContent.includes('Recent · T1 Claude Code Skill invoked S1'));
btn(v, 'Expand').onclick(); assert.strictEqual(ovEventsOpen, true); ovEventsOpen = false;
// 정리할 것: 빠진 지침 2, Codex 스킬 1, 연결 끊김 1 -> 3건
let rows = todos(v);
assert.strictEqual(rows.length, 3);
assert(v.textContent.includes('3 items'));
assert(rows[0].textContent.includes('2 instruction files are missing.') && rows[0].textContent.includes('AGENTS.md, rules') && !rows[0].textContent.includes('more'));
assert.strictEqual(rows[0].find(e => e.title === '/Users/me/.cursor/rules').length, 1);
btn(rows[0], 'How to create').onclick();
assert.strictEqual(target, 'Instructions & agents (read-only)'); assert.strictEqual(insFilter, 'none');
assert(rows[1].textContent.includes("1 Codex plugin skill can't be switched here."));
assert(btn(rows[1], 'Copy Codex launch command'));
assert(rows[2].textContent.includes('.agents/skills not linked'));
btn(rows[2], 'Link settings').onclick(); assert.deepStrictEqual(setup, ['/p', '', '', {kind: 'share'}]);
// 빠진 지침이 5개: 이름만 3개 + 「외 2개」, 같은 이름은 상위 폴더/이름
instr.files.push({exists: false, path: '/p/a/CLAUDE.md'}, {exists: false, path: '/p/b/CLAUDE.md'}, {exists: false, path: '/p/c/z.md'});
const many = todos(draw())[0].textContent;
assert(many.includes('AGENTS.md, rules, a/CLAUDE.md +2 more') && !many.includes('z.md'), many);
instr.files.length -= 3;
// 명령이 없으면 Codex 복사 단추를 숨긴다
const noCmd = draw(activity, {assigned: 'Dev', groups: [{...group, codex_command: ''}]});
assert.strictEqual(btn(noCmd, 'Copy Codex launch command'), undefined);
// 다 괜찮으면 0건, 초록 줄, 단추 없음
skills.link_dirs[1].on = true; skills.rows[2].skills.shift(); instr.files.splice(1);
v = draw(); rows = todos(v);
assert(v.textContent.includes('0 items') && rows.every(r => r.className === 'ov-todo ok'));
assert.strictEqual(rows.flatMap(r => r.find(e => e.tag === 'button')).length, 0);
assert(rows[2].textContent.includes('.claude/skills · .agents/skills linked'));
// 한국어
lang = 'ko'; skills.link_dirs[1].on = false; instr.files.push({name: 'AGENTS.md', exists: false, path: '/p/AGENTS.md'});
v = draw();
for(const text of ['워크트리 2곳에 「Dev」 적용', '지금 이 폴더의 에이전트', '이 폴더에서 정리할 것', '2건', '작업 중', '연결 안 됨', '그룹 보기', '지침 보기'])
  assert(v.textContent.includes(text) || btn(v, text), text);
// 등록 안 된 폴더는 안내만
assert.strictEqual(draw({registered: false}).textContent, '프로젝트 선택');
"""
    result = subprocess.run([shutil.which("node"), "-"], input=with_page_helpers(script), capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


BOARD_CHECKS = r"""
const NOW = Date.now() / 1000;
const stg = (stage, ago, endAgo, task = '') => ({stage, task, start: NOW - ago, end: endAgo == null ? null : NOW - endAgo});
const live = {provider: 'claude', session: 'a', state: 'tool_started', tool_kind: 'read', at: NOW - 5, start: NOW - 4000,
  worktree: '/repo/wt', branch: 'feat', task: 'Fix login',
  stages: [stg('plan', 3000, 1200, 'Plan login'), stg('review', 1200, null, 'Fix login')],
  subagent_list: [{child: 'c', type: 'Explore', task: 'Find auth', start: NOW - 600, end: null, stages: [stg('scan', 600)]}],
  observations: [{kind: 'instruction_loaded', at: NOW - 3500, subject: 'CLAUDE.md'}, {kind: 'skill_invoked', at: NOW - 2000, subject: 'grill'},
                 {kind: 'skill_invoked', at: NOW - 1900, subject: 'grill'}, {kind: 'skill_read', at: NOW - 100, subject: 'tdd'}],
  tool_times: [NOW - 2500, NOW - 50, NOW - 40]};
const bare = {provider: 'codex', session: 'b', state: 'turn_ended', at: NOW - 60, start: NOW - 300, worktree: '/repo', branch: 'main',
  task: '', stages: [], subagent_list: [], observations: [], tool_times: []};
const board = {title: 'Worktrees', registered: true, project_dir: '/repo', providers: {claude: 'Claude Code', codex: 'Codex'},
  sessions: [bare, live], worktrees: [{path: '/repo', branch: 'main'}, {path: '/repo/wt', branch: 'feat'}, {path: '/repo/idle', branch: 'old'}]};
const draw = () => { const c = new El('div'); renderWorktreeBoard(c, board); return c; };
const groupResultBoard = new El('div');
renderWorktreeBoard(groupResultBoard, board, {rows:[{path:'/repo/new',result:{kind:'group',ok:true}}, {path:'/repo/bad',result:{kind:'group',ok:false,error:'failure reason'}}, {path:'/repo/unknown',result:{ok:true,rows:[]}}]});
assert(groupResultBoard.textContent.includes(T.en.group_auto_applied));
const approvalDetails = groupResultBoard.find(e=>e.tag==='details' && e.textContent.includes(T.en.group_auto_approval));
assert.strictEqual(approvalDetails.length,1); assert(!approvalDetails[0].open);
assert(groupResultBoard.textContent.includes(T.en.group_auto_apply_failed) && !groupResultBoard.textContent.includes('failure reason'));
assert(groupResultBoard.find(e => e.title === 'failure reason').length === 1);
assert(!groupResultBoard.textContent.includes('/repo/unknown'));
const unavailableBoard = new El('div');
renderWorktreeBoard(unavailableBoard, {registered:false}, {rows:[{path:'/repo/available-result',result:{kind:'group',ok:true}}]});
assert(unavailableBoard.textContent.includes(T.en.group_auto_applied));
// 목록: 진행 중인 세션이 먼저, 워크트리 칸·작업·단계, 세션 아래 하위 에이전트 줄, 접힌 빈 워크트리
let c = draw();
const rows = c.find(e => e.tag === 'tr' && e.dataset.session);
assert.deepStrictEqual(rows.map(r => r.dataset.session), ['claude:a', 'codex:b']);
assert.strictEqual(rows[0].className, 'sel');
const cells = rows[0].children.map(td => td.textContent);
assert.deepStrictEqual(cells.slice(0, 2), ['feat/repo/wt', 'Fix loginClaude CodeWorking · Read']);
assert(cells[2].startsWith('plan›review20 min'), cells[2]);
assert.deepStrictEqual(rows[0].children[2].find(e => /^wtb-tr /.test(e.className)).map(e => e.title), ['Plan login', 'Fix login']);
assert.strictEqual(cells.length, 3);
assert.strictEqual(rows[0].children[0].rowSpan, 2);   // 세션 줄 + 하위 에이전트 줄
const sub = c.find(e => e.tag === 'tr' && e.className.startsWith('wtb-subrow'));
assert.strictEqual(sub.length, 1);
assert.strictEqual(sub[0].className, 'wtb-subrow sel');
assert.strictEqual(sub[0].children[0].textContent, '↳ Find authExploreWorking');
assert(sub[0].children[1].textContent.startsWith('scan10 min'), sub[0].children[1].textContent);
assert.strictEqual(rows[1].children[2].textContent, T.en.wtb_chip_none);
assert(c.textContent.includes(T.en.wtb_idle(1, false)));
assert.deepStrictEqual(c.find(e => e.tag === 'button' && e.className.startsWith('skt-chip')).map(e => e.textContent), ['All 2', 'Working 1', 'Awaiting approval 0', 'Undeclared 1']);
// 아래 기록: 단계마다 한 줄(시간·길이·단계·작업), 읽은 것은 같은 것을 한 번만, 지금 단계 표시, 그 단계에 띄운 하위 에이전트
const logRows = c.find(e => /^wtb-lr( |$)/.test(e.className));
assert.deepStrictEqual(logRows.map(e => e.className), ['wtb-lr', 'wtb-lr', 'wtb-lr cur']);
const logText = logRows.map(e => e.textContent);
assert(logText[0].includes(T.en.wtb_before) && logText[0].includes('CLAUDE.md'), logText[0]);
assert(logText[1].includes('30 minplanPlan login') && logText[1].includes('grill invoked') && !logText[1].includes('grill invokedgrill') && logText[1].includes('1 tool call'), logText[1]);
assert(logText[2].includes('–now20 minreviewFix login') && logText[2].includes('tdd read') && logText[2].includes('2 tool calls'), logText[2]);
assert(logText[2].endsWith('↳ Find auth · scan · Working'), logText[2]);
// 도식: 범위(1시간)보다 먼저 시작한 막대는 잘림 표시와 왼쪽 화살표, 승인 대기는 빗금
const bars = wtbSessionBars(live, NOW - 3600, NOW);
assert.deepStrictEqual(bars.map(b => [b.kind, b.label, b.clipped]), [['none', '', true], ['done', 'plan', false], ['cur', 'review', false]]);
assert.deepStrictEqual(wtbSessionBars({...live, state: 'approval_requested', at: NOW - 30}, NOW - 600, NOW).map(b => [b.kind, b.clipped]),
  [['cur', true], ['wait', false]]);   // 범위 전에 끝난 plan은 그리지 않는다
wtbView = 'diagram'; c = draw();
const svgRows = c.find(e => e.tag === 'g' && e['data-session']);
assert.deepStrictEqual(svgRows.map(g => g['data-session']), ['claude:a', 'codex:b']);
assert.strictEqual(svgRows[0].find(e => e.tag === 'path' && e.class === 'clip none').length, 1);
assert.strictEqual(svgRows[0].find(e => e.tag === 'path' && e.class === 'conn').length, 1);
assert(svgRows[0].find(e => e.tag === 'text').some(e => e.textContent.startsWith('↳ Find auth')));
assert(svgRows[0].find(e => e.tag === 'title').some(e => e.textContent.startsWith('Fix login · review · ') && e.textContent.endsWith('now · 20 min')));
// 「선언 전」 막대는 글자 없이 점선과 툴팁만 남긴다
assert(!c.find(e => e.tag === 'text').some(e => e.textContent === T.en.wtb_before));
assert(svgRows[0].find(e => e.tag === 'rect' && e.class === 'bar none')[0].find(e => e.tag === 'title')[0].textContent.startsWith(T.en.wtb_before + ' · '));
// 막대 안에 안 들어가는 짧은 막대의 이름은 막대 오른쪽에 쓴다
Object.assign(live.subagent_list[0], {start: NOW - 900, end: NOW - 840, stages: [stg('scan', 900, 840)]});
wtbSubOpen.add('claude:a');
assert.strictEqual(draw().find(e => e.tag === 'text' && e.class === 'lbl done sm out' && e.textContent === 'scan').length, 1);
wtbSubOpen.clear();
// 끝난 하위 에이전트는 보이는 범위 안이어도 접고, 접힌 동안 부모 줄 위에 단계 막대보다 먼저(뒤에) 반투명 상자로 그린다(같은 x 배율, 최소 4px).
// 상자를 누르면 펼쳐 줄로 보이고 상자는 사라진다.
const aRow = () => draw().find(e => e.tag === 'g' && e['data-session'] === 'claude:a')[0];
let row = aRow(), box = row.find(e => e.tag === 'rect' && e.class === 'subbox');
assert(!row.find(e => e.tag === 'text').some(e => e.textContent.startsWith('↳ Find auth')));
assert.strictEqual(box.length, 1);
assert(row.children.indexOf(box[0]) < row.children.findIndex(e => e.tag === 'rect' && /^bar /.test(e.class)));
assert(Math.abs(box[0].x - (330 + 2700 / 3600 * 880)) < 1 && Math.abs(box[0].width - 60 / 3600 * 880) < 1, JSON.stringify([box[0].x, box[0].width]));
box[0].onclick({stopPropagation(){}});
row = aRow();
assert(row.find(e => e.tag === 'text').some(e => e.textContent.startsWith('↳ Find auth')) && !row.find(e => e.class === 'subbox').length);
wtbSubOpen.clear();
Object.assign(live.subagent_list[0], {end: NOW - 899});
assert.strictEqual(aRow().find(e => e.class === 'subbox')[0].width, 4);
// 지금 바로 앞에서 시작하고 끝난 실행도 최소 폭 상자가 오른쪽 경계(X1 = 330 + 880)를 넘지 않는다
Object.assign(live.subagent_list[0], {start: NOW - 2, end: NOW - 1});
box = aRow().find(e => e.class === 'subbox')[0];
assert(box.width === 4 && box.x + box.width <= 1210, JSON.stringify([box.x, box.width]));
// 지금에서 끝나는 짧은 막대는 오른쪽에 자리가 없어 왼쪽에 쓴다
Object.assign(live.subagent_list[0], {start: NOW - 30, end: null, stages: [stg('scan', 30)]});
assert.strictEqual(draw().find(e => e.tag === 'text' && e.class === 'lbl cur sm out left' && e.textContent === 'scan').length, 1);
// 범위 밖에서 끝난 하위 에이전트는 세션마다 한 줄로 접고, 누르면 펼친다(도는 것은 그대로 줄로 보인다)
live.subagent_list.push({child: 'o', type: 'Explore', task: 'Old', start: NOW - 72000, end: NOW - 70000, stages: []});
c = draw();
assert(!c.find(e => e.tag === 'text').some(e => e.textContent.startsWith('↳ Old')));
assert.strictEqual(c.find(e => e.tag === 'text' && e.textContent === T.en.wtb_sub_ended(1, false)).length, 1);
wtbView = 'list'; c = draw();
assert.deepStrictEqual(c.find(e => e.tag === 'tr' && e.className.startsWith('wtb-subrow')).map(r => r.textContent.slice(0, 7)), ['↳ Find ', T.en.wtb_sub_ended(1, false).slice(0, 7)]);
assert.strictEqual(c.find(e => e.tag === 'td' && e.className === 'wtb-wt')[0].rowSpan, 3);
c.find(e => e.tag === 'button' && e.textContent === T.en.wtb_sub_ended(1, false))[0].onclick({stopPropagation(){}});
assert.strictEqual(draw().find(e => e.tag === 'tr' && e.className.startsWith('wtb-subrow')).length, 3);
wtbSubOpen.clear(); live.subagent_list.pop(); wtbView = 'diagram';
lang = 'ko'; draw(); wtbView = 'list'; draw(); lang = 'en';
// 급한 순서: 승인 대기 → 작업 중 → 대기 → 소식 없음 → 종료. 워크트리 묶음은 가장 급한 세션을, 묶음 안도 같은 순서를 따른다.
const mk = (session, state, ago, worktree) => ({...bare, provider: 'codex', session, state, at: NOW - ago, worktree});
board.sessions.push(mk('w', 'approval_requested', 2000, '/repo'), mk('u', 'unknown', 1000, '/repo/u'), mk('e', 'session_ended', 10, '/repo/e'));
const order = () => draw().find(e => (e.tag === 'tr' && e.dataset.session) || (e.tag === 'g' && e['data-session'])).map(e => e.dataset.session || e['data-session']);
// 목록도 종료된 세션(소식 없음 포함)을 도식과 같은 줄·글자로 접는다. 다 끝난 워크트리 묶음은 접힌 동안 숨는다.
assert.deepStrictEqual(order(), ['codex:w', 'codex:b', 'claude:a']);
const listFold = draw().find(e => e.tag === 'button' && e.textContent === 'Ended sessions 1 · no news 1 · folded ▸');
assert.strictEqual(listFold.length, 1);
listFold[0].onclick();   // 같은 wtbEndedOpen이라 목록에서 펴면 도식도 펴져 있다
assert.deepStrictEqual(order(), ['codex:w', 'codex:b', 'claude:a', 'codex:u', 'codex:e']);
wtbView = 'diagram';
assert.deepStrictEqual(order(), ['codex:w', 'codex:b', 'claude:a', 'codex:u', 'codex:e']);
wtbView = 'list';
// 소식 없음(unknown)은 종료와 따로: 점선 점, 「No news · N min」과 툴팁, 접기 줄에서 따로 세기, 도식의 점선 꼬리
c = draw();
const uRow = c.find(e => e.tag === 'tr' && e.dataset.session === 'codex:u')[0], uAg = uRow.find(e => e.className === 'wtb-ag')[0];
assert.strictEqual(uAg.find(e => e.tag === 'i')[0].className, 'wtb-sd u');
assert(uAg.textContent.includes('No news · 17 min') && uAg.title === T.en.wtb_unknown_tip, uAg.textContent);
assert(!c.find(e => e.tag === 'tr' && e.dataset.session === 'codex:e')[0].textContent.includes('No news'));
wtbView = 'diagram'; wtbEndedOpen = false; c = draw();
assert(c.find(e => e.tag === 'button' && e.textContent === 'Ended sessions 1 · no news 1 · folded ▸').length === 1);
assert(T.en.wtb_ended(2, 0, true) === 'Ended sessions 2 · shown ▾');
wtbEndedOpen = true; c = draw();
const tail = g => g.find(e => e.tag === 'rect' && e.class === 'bar unk');
assert.strictEqual(tail(c.find(e => e.tag === 'g' && e['data-session'] === 'codex:u')[0]).length, 1);
assert.strictEqual(tail(c.find(e => e.tag === 'g' && e['data-session'] === 'codex:e')[0]).length, 0);
lang = 'ko'; draw(); lang = 'en'; wtbView = 'list';
// 상태점 모양: 목록과 도식이 같은 값으로 승인 대기는 삼각형, 종료는 사각형, 나머지는 원으로 그리고, 두 보기 모두 범례 한 줄을 둔다
const dotOf = (c, k) => c.find(e => e.tag === 'tr' && e.dataset.session === k)[0].find(e => e.tag === 'i')[0].className;
c = draw();
assert.deepStrictEqual(['codex:w', 'codex:b', 'claude:a', 'codex:u', 'codex:e'].map(k => dotOf(c, k)), ['wtb-sd a', 'wtb-sd i', 'wtb-sd w', 'wtb-sd u', 'wtb-sd e']);
assert.strictEqual(c.find(e => e.className === 'wtb-legend').length, 1);
wtbView = 'diagram'; c = draw();
const svgDotEl = (c, k) => c.find(e => e.tag === 'g' && e['data-session'] === k)[0].find(e => /^dot /.test(e.class))[0];
assert.deepStrictEqual(['codex:w', 'claude:a', 'codex:b', 'codex:u', 'codex:e'].map(k => [svgDotEl(c, k).tag, svgDotEl(c, k).class]),
  [['path', 'dot a'], ['circle', 'dot w'], ['circle', 'dot i'], ['circle', 'dot u'], ['rect', 'dot e']]);
assert.deepStrictEqual(c.find(e => e.className === 'wtb-legend')[0].children.map(e => [e.children[0].className, e.textContent]),
  [['wtb-sd a', 'Awaiting approval'], ['wtb-sd w', 'Working'], ['wtb-sd i', 'Idle'], ['wtb-sd u', 'No news'], ['wtb-sd e', 'Ended']]);
assert.strictEqual(c.find(e => e.tag === 'button' && e.className === 'wtb-fold')[0].textContent, 'Ended sessions 1 · no news 1 · shown ▾');
wtbView = 'list'; wtbEndedOpen = false;
// 15분이 안 된 unknown(단계 선언만 남은 세션)은 소식 없음이 아니다: 작업 중 순위, 접지 않음, 점선 점·꼬리·「No news」 없음
board.sessions.push({...mk('y', 'unknown', 60, '/repo/y'), stages: [stg('plan', 300, null)]});
wtbEndedOpen = true;
assert.deepStrictEqual(order(), ['codex:w', 'codex:b', 'claude:a', 'codex:y', 'codex:u', 'codex:e']);
wtbEndedOpen = false;
c = draw();
const yAg = c.find(e => e.tag === 'tr' && e.dataset.session === 'codex:y')[0].find(e => e.className === 'wtb-ag')[0];
assert(yAg.textContent.includes(T.en.activity_states.unknown) && !yAg.textContent.includes('No news') && !yAg.title, yAg.textContent);
assert.notStrictEqual(dotOf(c, 'codex:y'), 'wtb-sd u');
wtbView = 'diagram'; c = draw();
const yRow = c.find(e => e.tag === 'g' && e['data-session'] === 'codex:y')[0];
assert(yRow && !tail(yRow).length);
assert.strictEqual(c.find(e => e.tag === 'button' && e.className === 'wtb-fold')[0].textContent, 'Ended sessions 1 · no news 1 · folded ▸');
wtbView = 'list';
// 60분 이상 길이는 시간 단위: 소식 없음과 단계 칩 옆 경과가 같은 규칙을 쓴다
assert.strictEqual(wtbStateWord(mk('h', 'unknown', 6 * 3600 + 900, '/repo')), 'No news · 6 h');
lang = 'ko';
assert.strictEqual(wtbStateWord(mk('h', 'unknown', 6 * 3600 + 900, '/repo')), '소식 없음 · 6시간');
assert.strictEqual(wtbTrail([stg('plan', 5400, null)], true, NOW).textContent, 'plan1시간째');
lang = 'en';
// 시간 단위는 원래 초로 정한다: 59분 30초는 「59 min」이지 「1 h」가 아니다
assert.deepStrictEqual([3570, 3599, 3600].map(wtbLen), ['59 min', '59 min', '1 h']);
// 도식의 단계 막대를 누르면 그 세션을 고르고 아래 기록의 그 단계 줄로 스크롤하며 잠깐 강조한다
wtbView = 'diagram'; wtbSelected = 'claude:a'; let root = draw(), scrolled = null;
document.querySelectorAll = () => root.find(e => /^wtb-lr( |$)/.test(e.className));
El.prototype.scrollIntoView = function(){ scrolled = this; };
const planBar = root.find(e => e.tag === 'g' && e['data-session'] === 'claude:a')[0].find(e => e.tag === 'rect' && e.class === 'bar done')[0];
planBar.onclick({stopPropagation(){}});
assert.strictEqual(scrolled.className, 'wtb-lr flash');
assert(scrolled.textContent.includes('planPlan login'), scrolled.textContent);
// 6h·24h: 모든 줄이 쉬는 구간을 48px 지그재그 띠로 접고 가운데에 길이를 쓴다. 막대도 같은 배율이라 띠 바로 뒤에서 시작한다.
// 단추로 펴면 기기에 기억하고, 10m·1h는 접지 않는다.
wtbRange = 86400; root = draw();
const gapText = r => r.find(e => e.tag === 'g' && e.class === 'gap').map(g => g.find(e => e.tag === 'text')[0].textContent);
assert.deepStrictEqual(gapText(root), ['22 h']);
assert.strictEqual(root.find(e => e.tag === 'g' && e['data-session'] === 'claude:a')[0].find(e => e.tag === 'rect' && e.class === 'bar none')[0].x, 330 + 48);
root.find(e => e.tag === 'button' && e.textContent === T.en.wtb_gaps(false))[0].onclick();
assert.strictEqual(__store['agent-hud-wt-gaps'], 'open');
assert.deepStrictEqual(gapText(draw()), []);
wtbGapsOpen = false; wtbRange = 3600;
assert.deepStrictEqual(gapText(draw()), []);
wtbView = 'list';
// 「a」: 다음 승인 대기 세션을 화면 순서대로 돌아가며 고르고 그 줄로 스크롤한다(가리는 필터는 「전체」로). 입력칸·수정키·다른 탭에서는 무시한다.
let activeTab = 'Worktrees';
board.sessions.push(mk('v', 'approval_requested', 3000, '/repo/v'));
lastState = {panels: [board]}; root = draw(); wtbFilter = 'working';
document.querySelectorAll = sel => sel === '.wtb-lr' ? [] : root.find(e => e.dataset?.session);
const press = (o = {}) => __listeners.keydown({key: 'a', target: {tagName: 'BODY'}, preventDefault(){}, ...o});
press();
assert.deepStrictEqual([wtbSelected, wtbFilter, scrolled.dataset.session], ['codex:w', 'all', 'codex:w']);
press(); assert.strictEqual(wtbSelected, 'codex:v');
press(); assert.strictEqual(wtbSelected, 'codex:w');
press({target: {tagName: 'INPUT'}}); press({metaKey: true}); press({ctrlKey: true}); press({altKey: true}); press({key: 'b'});
activeTab = 'Groups'; press(); activeTab = 'Worktrees';
assert.strictEqual(wtbSelected, 'codex:w');
// 토스트: 처음 받은 상태의 승인 대기(w·v)는 띄우지 않고, 다음 갱신에서 새로 승인 대기가 된 세션만 「Awaiting approval: 작업」으로 띄운다.
// 누르면 워크트리 탭에서 그 세션을 고르고 토스트를 닫는다. 5초 뒤에는 저절로 닫힌다.
document.body = new El('body');
El.prototype.remove = function(){ for(const p of [document.body, ...document.body.find(() => true)]) p.children = p.children.filter(x => x !== this); };
const timers = []; globalThis.setTimeout = fn => timers.push(fn);
const toasts = () => document.body.find(e => e.className === 'wtb-toast').map(e => e.textContent);
wtbToastApprovals({panels: [board]});
assert.deepStrictEqual(toasts(), []);
board.sessions.push({...mk('n', 'approval_requested', 5, '/repo/n'), task: 'Ship it'});
wtbToastApprovals({panels: [board]});
assert.deepStrictEqual(toasts(), ['Awaiting approval: Ship it']);
wtbToastApprovals({panels: [board]});
assert.deepStrictEqual(toasts(), ['Awaiting approval: Ship it']);   // 같은 세션은 다시 띄우지 않는다
document.body.find(e => e.className === 'wtb-toast')[0].onclick();
assert.deepStrictEqual([wtbSelected, toasts()], ['codex:n', []]);
board.sessions.push(mk('m', 'approval_requested', 5, '/repo/m'));
wtbToastApprovals({panels: [board]});
assert.deepStrictEqual(toasts(), ['Awaiting approval: ' + T.en.wtb_no_task]);
timers.forEach(fn => fn());
assert.deepStrictEqual(toasts(), []);
// 프로젝트를 바꾼 뒤 첫 상태는 기준으로만 삼는다
wtbToastApprovals({panels: [{...board, project_dir: '/other', sessions: [mk('z', 'approval_requested', 5, '/other')]}]});
assert.deepStrictEqual(toasts(), []);
// 같은 세션이 두 갱신 사이에 승인을 마치고 다시 승인 대기에 들어가면(state_since가 바뀜) 새 알림으로 띄운다
wtbToastApprovals({panels: [board]});
board.sessions.find(x => x.session === 'n').state_since = NOW - 1;
wtbToastApprovals({panels: [board]});
assert.deepStrictEqual(toasts(), ['Awaiting approval: Ship it']);
// 프로젝트를 바꾸면 이전 프로젝트의 토스트를 지운다
wtbToastApprovals({panels: [{...board, project_dir: '/other', sessions: []}]});
assert.deepStrictEqual(toasts(), []);
// 탭이 숨겨진 동안 생긴 것은 보류했다가 다시 보일 때 아직 승인 대기인 것만 띄우고 그때 5초 타이머를 건다
wtbToastApprovals({panels: [board]});
document.hidden = true;
board.sessions.push({...mk('h1', 'approval_requested', 5, '/repo/h'), task: 'Held'}, {...mk('h2', 'approval_requested', 5, '/repo/h'), task: 'Gone'});
wtbToastApprovals({panels: [board]});
board.sessions.find(x => x.session === 'h2').state = 'turn_ended';
wtbToastApprovals({panels: [board]});
const timersBefore = timers.length;
assert.deepStrictEqual(toasts(), []);
document.hidden = false; __listeners.visibilitychange();
assert.deepStrictEqual([toasts(), timers.length - timersBefore], [['Awaiting approval: Held'], 1]);
// 「선언 전」 줄이 기록에 없는 세션(첫 선언 전에 읽은 것·도구·하위 에이전트 없음)의 선언 전 막대를 누르면 고르기만 하고 엉뚱한 줄로 가지 않는다
board.sessions.push({...bare, session: 'p', state: 'tool_started', at: NOW - 5, start: NOW - 900, worktree: '/repo/p', stages: [stg('plan', 600, null)]});
wtbView = 'diagram'; wtbSelected = 'codex:p'; root = draw(); scrolled = null;
document.querySelectorAll = sel => sel === '.wtb-lr' ? root.find(e => /^wtb-lr( |$)/.test(e.className)) : [];
assert.strictEqual(document.querySelectorAll('.wtb-lr').length, 1);
wtbSelected = 'claude:a';
root.find(e => e.tag === 'g' && e['data-session'] === 'codex:p')[0].find(e => e.tag === 'rect' && e.class === 'bar none')[0].onclick({stopPropagation(){}});
assert.deepStrictEqual([wtbSelected, scrolled], ['codex:p', null]);
// 접은 구간 띠 배경은 줄들 뒤에 깔고(소식 없음 꼬리를 가리지 않게) 위에는 지그재그 선과 글자만 둔다
wtbRange = 86400; root = draw();
const svgKids = root.find(e => e.tag === 'svg')[0].children;
assert(svgKids.findIndex(e => e.class === 'gap-bg') < svgKids.findIndex(e => e.class === 'row'));
assert.strictEqual(svgKids.find(e => e.class === 'gap-bg').find(e => e.tag === 'rect').length, 1);
assert.strictEqual(svgKids.find(e => e.class === 'gap').find(e => e.tag === 'rect').length, 0);
wtbRange = 3600; wtbView = 'list';
// 승인 대기만 기다린 시간을 붙인다(state_since, 없으면 at). 목록 글자와 도식 점·빗금 막대 툴팁이 같은 글자를 쓴다.
const asked = {...mk('q', 'approval_requested', 120, '/repo/q'), state_since: NOW - 420};
assert.strictEqual(wtbStateWord(asked), 'Awaiting approval · 7 min');
assert.strictEqual(wtbStateWord({...asked, state_since: undefined}), 'Awaiting approval · 2 min');
lang = 'ko'; assert.strictEqual(wtbStateWord(asked), '승인 대기 · 7분째'); lang = 'en';
board.sessions.push(asked);
assert(draw().find(e => e.tag === 'tr' && e.dataset.session === 'codex:q')[0].textContent.includes('Awaiting approval · 7 min'));
// 단계를 선언하지 않은 승인 대기 세션은 도식 막대 글자를 짧은 「Awaiting approval」로, 툴팁에는 경과까지 쓴다
const qBars = wtbSessionBars({...asked, start: NOW - 900}, NOW - 3600, NOW);
assert.deepStrictEqual(qBars.map(b => [b.kind, b.label, b.tip]), [['none', 'Awaiting approval', 'Awaiting approval · 7 min'], ['wait', 'Awaiting approval', 'Awaiting approval · 7 min']]);
wtbView = 'diagram';
const qTips = draw().find(e => e.tag === 'g' && e['data-session'] === 'codex:q')[0].find(e => e.tag === 'title').map(e => e.textContent);
assert(qTips.includes('Awaiting approval · 7 min') && qTips.some(x => x.startsWith('Awaiting approval · 7 min · ')), qTips);
wtbView = 'list';
// 진행률: 지금 단계 칩(목록 단계 칸, 아래 기록 줄)에만 배경 채움과 「NN%」 툴팁을 단다. 지난 단계(plan 90)와 null은 그대로, 도식 지금 막대는 툴팁에만.
live.stages[0].progress = 90; live.stages[1].progress = 40; wtbSelected = 'claude:a';
const filled = c => c.find(e => /^wtb-tr/.test(e.className) && e.style.backgroundImage).map(e => [e.className, e.title, e.style.backgroundImage.includes(' 40%, transparent 40%)')]);
assert.deepStrictEqual(filled(draw()), [['wtb-tr cur', 'Fix login · 40%', true], ['wtb-tr cur', '40%', true]]);
wtbView = 'diagram';
assert(draw().find(e => e.tag === 'title').some(e => e.textContent.startsWith('Fix login · review · ') && e.textContent.endsWith(' · 40%')));
wtbView = 'list'; live.stages[1].progress = null;
assert.deepStrictEqual(filled(draw()), []);
"""


def check_worktree_board(js):
    """워크트리 탭: 목록(세션·하위 에이전트), 도식 막대 잘림·화살표, 아래 띠의 단계별 나눔을 최소 DOM으로 그린다."""
    head = WT_HARNESS.split("__T__")[0]
    table = re.search(r"const T = \{.*?\n\};", js, re.S).group(0)
    fns = (re.search(r"const ACTIVITY_WORKING = .*?\n", js).group(0)
           + re.search(r"function gcEl.*?\n}\n", js, re.S).group(0)
           + re.search(r"function segControl.*?\n}\n", js, re.S).group(0)
           + js[js.index("// ---- 워크트리 탭"):js.index("// ---- 스킬 탭 (#52)")])
    script = head + table + r"""
let lang = 'en'; const t = () => T[lang];
let wtbView = 'list', polling = true, lastState = null;
const __store = {};
const localStorage = {getItem: k => __store[k] ?? null, setItem: (k, v) => { __store[k] = String(v); }};
const paintBody = () => {}, baseName = p => p.split('/').pop();
document.createElementNS = (ns, tag) => { const e = new El(tag); e.setAttribute = (k, v) => { e[k] = v; }; return e; };
""" + fns + BOARD_CHECKS
    r = subprocess.run([shutil.which("node"), "-"], input=with_page_helpers(script), capture_output=True, text=True)
    assert r.returncode == 0, f"워크트리 탭 실행 검사 실패:\n{r.stderr}"
    # 프로젝트를 바꾸는 두 길(chooseProject·forgetProject)이 모두 거치는 곳에서 이전 프로젝트의 토스트를 지운다.
    clear = js[js.index("function clearPreviousOverview"):js.index("function chooseProject")]
    assert "wtbDropToasts()" in clear, "프로젝트를 바꿀 때 승인 대기 토스트를 지우지 않는다"


def check_headline_grouping(js):
    code = js[js.index("function renderHeadline()"):js.index("// 본문 위 막대")]
    table = re.search(r"const T = \{.*?\n\};", js, re.S).group(0)
    script = r"""
const assert = require('assert');
const box = {innerHTML:'', hidden:false};
const link = {};
const document = {getElementById: id => id === 'sbSummary' ? box : link};
let lastLoad, lang = 'ko', selectedTab = '', redraws = 0; const shortAgent = a => a.replace(' CLI','');
const selectTab = tab => selectedTab = tab, rerender = () => redraws++;
""" + table + "\nconst t = () => T[lang];\n" + code + r"""
lastLoad = {'Claude Code':{instructions:3,skills:67,tokens:null}, 'Codex':{instructions:3,skills:67,tokens:null}, 'Gemini CLI':{instructions:3,skills:67,tokens:null}};
renderHeadline(); assert.strictEqual((box.innerHTML.match(/토큰 미측정/g) || []).length, 1);
assert(box.innerHTML.includes('Claude Code, Codex, Gemini'));
assert(box.innerHTML.includes('지침 3개 · 스킬 67개') && box.innerHTML.includes(T.ko.sb_sum_more));
assert(box.innerHTML.includes('<button type="button" id="sbSumMore">'));
assert.strictEqual(typeof link.onclick, 'function'); link.onclick();
assert.strictEqual(selectedTab, 'Instructions & agents (read-only)'); assert.strictEqual(redraws, 1);
lastLoad.Codex.tokens = 123; renderHeadline();
assert(box.innerHTML.includes('Claude Code, Gemini') && box.innerHTML.includes('약 123토큰'));
lastLoad['Gemini CLI'].truncated = true; renderHeadline();
assert(box.innerHTML.includes(T.ko.hl_truncated));
"""
    result = subprocess.run([shutil.which("node"), "-"], input=with_page_helpers(script), capture_output=True, text=True)
    assert result.returncode == 0, f"시작 양 요약 검사 실패:\n{result.stderr}"


def check_onboarding(js):
    """처음 시작: 언어, 상태, 복사 및 접기 결과를 DOM으로 확인한다."""
    table = re.search(r"const T = \{.*?\n\};", js, re.S).group(0)
    code = js[js.index("let onboardingOpen ="):js.index("let stateRequest =")]
    lang_code = re.search(r"function setLang\(l\)\{.*?\n\}", js, re.S).group(0)
    script = r"""
const assert = require('assert');
class El {
  constructor(tag){ this.tag = tag; this.children = []; this._text = ''; this.dataset = {}; }
  appendChild(c){ this.children.push(c); return c; }
  append(...cs){ cs.forEach(c => this.appendChild(c)); }
  replaceChildren(){ this.children = []; }
  contains(e){ return this.find(x => x === e).length > 0; }
  querySelector(sel){ const key = /data-ob-key="([^"]+)"/.exec(sel)?.[1]; return this.find(e => e.dataset.obKey === key)[0] || null; }
  focus(){ document.activeElement = this; }
  set textContent(v){ this._text = String(v); }
  get textContent(){ return this._text + this.children.map(c => c.textContent).join(''); }
  find(pred){ return [...(pred(this) ? [this] : []), ...this.children.flatMap(c => c.find(pred))]; }
}
const host = new El('host'), dataStore = {};
const document = {getElementById: () => host};
const localStorage = {getItem: k => dataStore[k] || null, setItem: (k,v) => dataStore[k] = v, removeItem: k => delete dataStore[k]};
let copied = ''; const navigator = {clipboard: {writeText: async v => copied = v}};
const window = {prompt(){ throw Error('unexpected prompt'); }};
function gcEl(tag, cls, text){ const e = new El(tag); e.className = cls; if(text) e.textContent = text; return e; }
let lang = 'en', activeTab = 'Activity'; const t = () => T[lang];
let lastState = {panels: [{files: [], sync_project: '/p'}]}, lastStateUrl = '/s', saveFormRequest, saveCurrentSwitchesRequest, selectedProject = '';
const selectTab = () => {}, rerender = () => {}, stateUrl = () => '/s', tick = () => {};
const renderLangToggle = () => {}, renderHeadline = () => {}, renderTopBar = () => {}, renderPeriod = () => {}, renderTabs = () => {}, renderRefreshStatus = () => {}, renderDamagedFiles = () => {};
""" + table + code + lang_code + r"""
(async () => {
// S5: 프로젝트 없이도 Antigravity 연결 설정 출력만 복사할 수 있다.
const unregistered = {agents:[{id:'agy',name:'Antigravity',hook:'missing',enabled:null}], project_count:0, sessions:false, group_count:0, project:'', commands:{}, hook_commands:{agy:'print agy hooks'}};
renderOnboarding(unregistered);
assert(host.find(e => e.dataset.obKey === 'copy-agy').length === 1);
await host.find(e => e.dataset.obKey === 'copy-agy')[0].onclick();
assert.strictEqual(copied, 'print agy hooks');
assert(host.textContent.includes(T.en.ob_agy_merge_help));
const d = {agents:[{id:'claude', name:'Claude Code', hook:'installed', enabled:false}], project_count:1, sessions:false, group_count:0, project:'/p', enabled_skills:1, commands:{claude:{enable:"connect command"}}};
renderOnboarding(d);
activeTab = 'Groups'; renderOnboarding(d); assert.strictEqual(host.children.length, 0);
activeTab = 'Activity'; renderOnboarding(d); assert(host.children.length);
assert(host.textContent.includes('1/4 complete'));
d.agents.push({id:'ready',name:'Ready Agent',hook:'installed',enabled:true}); renderOnboarding(d); assert(!host.textContent.includes('Ready Agent'));
d.agents[1].stage_requests={enabled:false,reason:'command'}; renderOnboarding(d);
assert(host.textContent.includes('Ready Agent') && host.textContent.includes(T.en.ob_stage_command));
assert(!host.find(e => e.dataset.obKey === 'copy-ready').length); d.agents.pop();
d.agents.push({id:'codex',name:'Codex',hook:'missing',enabled:false}); d.commands.codex={enable:'codex command'}; renderOnboarding(d);
assert.strictEqual(host.find(e=>e.tag==='p' && e.textContent===T.en.ob_command_help).length,1);
assert.strictEqual(host.find(e=>e.tag==='p' && e.textContent===T.en.ob_merge_help).length,1);
assert.strictEqual(host.find(e=>e.tag==='a' && e.href.includes('live-activity.md#connection')).length,1);
d.agents.pop(); renderOnboarding(d);
assert(!host.textContent.includes('Activity recording off'));
assert(!host.find(e => e.className === 'tooltag' && e.title?.startsWith('[hook] ')).length);
assert(host.find(e => e.className === 'gc-b p').length === 1);
assert(host.find(e => e.className === 'ob-step')[1].textContent === '✓ Add a project');
assert(host.find(e => e.className === 'ob-step')[2].textContent.includes('Not yet'));
assert(host.find(e => e.className === 'ob-more')[0].open !== true);
await host.find(e => e.dataset.obKey === 'copy-claude')[0].onclick();
assert.strictEqual(copied, 'connect command');
const focused = host.find(e => e.dataset.obKey === 'copy-claude')[0]; focused.focus();
renderOnboarding(d); assert.strictEqual(document.activeElement, focused);
d.sessions = true; renderOnboarding(d); assert.strictEqual(document.activeElement.dataset.obKey, 'copy-claude'); d.sessions = false;
const oldButton = host.find(e => e.dataset.obKey === 'copy-claude')[0]; selectedProject = '/other'; copied = 'unchanged'; await oldButton.onclick(); assert.strictEqual(copied, 'unchanged'); selectedProject = ''; renderOnboarding(d);
assert(host.textContent.includes('Copied'));
await host.find(e => e.dataset.obKey === 'ai')[0].onclick();
assert.strictEqual(copied, T.en.ob_prompt);
lastState.onboarding = d; setLang('ko');
assert(!host.textContent.includes('활동 기록 꺼짐'));
assert(host.textContent.includes('4단계 중 1단계 완료'));
assert(host.find(e => e.className === 'ob-more')[0].textContent.includes('첫 줄은 연결 설정을 출력만'));
d.agents[0].enabled = true; renderOnboarding(d);
assert(host.find(e => e.className === 'ob-step')[0].textContent === '✓ 에이전트 연결');
d.agents[0].stage_requests = {enabled:false, reason:'command'}; renderOnboarding(d);
assert(host.find(e => e.className === 'ob-step')[0].textContent.includes(T.ko.ob_stage_command));
assert(host.find(e => e.className === 'ob-step')[0].textContent.includes(T.ko.ob_stage_off));
assert(host.textContent.includes('4단계 중 2단계 완료'));
d.agents[0].stage_requests = {enabled:true, reason:null}; renderOnboarding(d);
assert(!host.find(e => e.className === 'ob-step')[0].textContent.includes(T.ko.ob_stage_command));
assert(host.find(e => e.className === 'ob-step')[2].textContent.includes('연결 후'));
assert(!host.find(e => e.dataset.obKey === 'save').length);
d.sessions = true; renderOnboarding(d);
assert(host.find(e => e.dataset.obKey === 'save').length === 1);
selectedProject = '/different'; renderOnboarding(d); assert(host.find(e => e.dataset.obKey === 'save')[0].disabled);
selectedProject = ''; renderOnboarding(d); host.find(e => e.dataset.obKey === 'save')[0].onclick();
assert.strictEqual(saveCurrentSwitchesRequest, '/p'); assert.strictEqual(saveFormRequest, '/p');
d.group_count = 1; renderOnboarding(d);
assert.strictEqual(host.find(e => e.tag === 'details')[0].open, false);
assert(!host.find(e => e.className === 'gc-b p').length);
assert(host.find(e => e.className === 'ob-step').every(e => e.children.length === 1));
localStorage.removeItem('agent-hud-onboarding-complete'); localStorage.setItem('agent-hud-onboarding-hidden', '1'); renderOnboarding(d);
assert.strictEqual(dataStore['agent-hud-onboarding-complete'], '1'); localStorage.removeItem('agent-hud-onboarding-hidden'); renderOnboarding(d);
onboardingOpen = null; onboardingWasComplete = false; d.sessions = false; renderOnboarding(d);
assert.strictEqual(host.find(e => e.tag === 'details')[0].open, false);
const close = host.find(e => e.dataset.obKey === 'close')[0]; close.onclick(); assert.strictEqual(host.children.length, 0);
localStorage.removeItem('agent-hud-onboarding-hidden'); onboardingOpen = true; renderOnboarding(d, true);
assert.strictEqual(host.find(e => e.tag === 'details')[0].open, true);
assert(host.find(e => e.tag === 'a').some(e => e.href.includes('GUIDE.ko.md#mcp로-에이전트-연결')));
lang = 'en'; renderOnboarding(d);
assert(host.find(e => e.tag === 'a').some(e => e.href.endsWith('docs/GUIDE.md#connect-an-agent-with-mcp')));
})().catch(e => { console.error(e); process.exit(1); });
"""
    result = subprocess.run([shutil.which("node"), "-"], input=with_page_helpers(script), capture_output=True, text=True)
    assert result.returncode == 0, f"처음 시작 DOM 검사 실패:\n{result.stderr}"


def check_onboarding_save(js):
    # 지시서: 처음 시작 단추는 현재 스위치 저장 모드를 열어 실제 구성원 저장 요청을 보낸다.
    fn = js[js.index("function renderSetupSave("):js.index("function renderGroupOutcome(")]
    script = r"""
const assert = require('assert');
class El {
 constructor(tag){ this.tag=tag; this.children=[]; this.value=''; this.checked=false; }
 appendChild(e){this.children.push(e); e.parent=this; return e;} append(...es){es.forEach(e=>this.appendChild(e));}
 after(e){this.parent.appendChild(e);} remove(){} focus(){}
 find(f){return [...(f(this)?[this]:[]),...this.children.flatMap(e=>e.find(f))];}
 querySelector(sel){return this.find(e=>'.'+e.className===sel)[0] || null;}
}
const document={createElement:t=>new El(t),createTextNode:t=>Object.assign(new El('text'),{textContent:t})};
const labels={group_snapshot:'Save', setup_name:'Name', setup_instructions:'Instructions',setup_include_global:'Global',setup_select_skills:'Skills',group_cancel_instructions:'Cancel',group_update_failed:'Error',error:'Error',setup_sources:'Sources',snapshot_skill_count:n=>`Skills saved: ${n}`,snapshot_empty_warning:'Empty group turns other skills off'};
const t=()=>labels; let selectedProject='/p',saveFormRequest='/p',saveCurrentSwitchesRequest='/p',savedSetup,polling=true,request;
const setTimeout=fn=>fn(),selectTab=()=>{},tick=async()=>{},postJSON=async (url,data)=>{request=data;return {ok:true}};
""" + fn + r"""
(async()=>{
 const c=new El('root'); renderSetupSave(c,{project_dir:'/p', project_skill_options:{example:[{source:'/p/example'}]}},{sync_project:'/p'});
 const form=c.find(e=>e.tag==='form')[0];
 const include=form.find(e=>e.tag==='input' && e.type==='checkbox')[0]; assert(include.checked && include.disabled);
 assert(form.find(e=>e.textContent && e.textContent.includes('Skills saved: 0')).length);
 assert(form.children.findIndex(e=>e.className==='panel-actions') < form.children.findIndex(e=>e.tag==='fieldset'));
 form.find(e=>e.tag==='input' && e.type==='text')[0].value='main'; await form.onsubmit({preventDefault(){}});
 assert.strictEqual(request.project_only,false); assert.strictEqual(request.require_members,true); assert.strictEqual(request.project,'/p');
})().catch(e=>{console.error(e);process.exit(1)});
"""
    result = subprocess.run([shutil.which("node"), "-"], input=with_page_helpers(script), capture_output=True, text=True)
    assert result.returncode == 0, f"처음 시작 그룹 저장 검사 실패:\n{result.stderr}"


def check_sidebar_labels(js):
    functions = js[js.index("function baseName(p)"):js.index("let sidebarQuery =")]
    functions += js[js.index("function renderSidebarList()"):js.index("// ?open=<플러그인>")]
    script = r"""
const assert = require('assert');
class El {
  constructor(tag){this.tag=tag; this.children=[]; this._text=''; this.className='';}
  set textContent(v){this._text=String(v);this.children=[];} get textContent(){return this._text+this.children.map(c=>c.textContent).join('');}
  set innerHTML(v){this._html=v;this.children=[];this._text='';} appendChild(c){this.children.push(c);return c;}
  setAttribute(k,v){this[k]=v;}
  find(f){return [...(f(this)?[this]:[]),...this.children.flatMap(c=>c.find(f))];}
}
const list = new El('list');
const document = {createElement:t=>new El(t),getElementById:()=>({querySelector:()=>list})};
const t = ()=>({sidebar_favorites:'Favorites',sidebar_recent:'Recent',sidebar_all:'All',pin_tip:'pin',unpin_tip:'unpin',forget_tip:'remove',add_project:'add',add_project_tip:'add',sidebar_no_match:'none',sidebar_forget_group:n=>`remove ${n}`} );
let sidebarQuery='', sidebarOpen={}, sidebarLastActive=null, lastPanels, favorites=['/one/alpha/dev'], recents={'/two/beta/dev':9}, picked='', removed='', selectedProject='';
const localStorage={setItem(){},removeItem(){}}; const saveFavorites=()=>{};
let confirms=[], removeCalls=[], allowRemove=false; const confirm=x=>{confirms.push(x);return allowRemove};
const postJSON=async (url, body)=>{removeCalls.push(body.path); return {ok:true}}; const tick=async()=>{}; const alert=()=>{}; const clearPreviousOverview=()=>{};
const chooseProject=p=>picked=p, forgetProject=p=>removed=p;
""" + functions + r"""
lastPanels={known_projects:['/one/alpha/dev','/two/beta/dev','/third/unique','/long/folder/extraordinarily-long-name'],project_dir:'/one/alpha/dev',project_groups:{}};
renderSidebarList();
let items=list.find(e=>e.className.startsWith('sb-item'));
assert.deepStrictEqual(items.map(e=>e.find(x=>x.className==='sb-name')[0].textContent),['devalpha','devbeta','unique','extraordinarily-long-name']);
assert.deepStrictEqual(items.map(e=>e.title),lastPanels.known_projects);
assert(items[0].className.includes('active') && items[0].className.includes('pinned'));
assert.strictEqual(items[0].find(e=>e.className==='sb-repo-name')[0].textContent,'dev');
assert.strictEqual(items[0].find(e=>e.className==='sb-repo-parent')[0].textContent,'alpha');
assert(items[2].find(e=>e.className==='sb-name-start').length && items[2].find(e=>e.className==='sb-name-end').length);
items[1].onclick(); assert.strictEqual(picked,'/two/beta/dev');
let stopped=false; items[1].find(e=>e.className==='sb-pin sb-rm')[0].onclick({stopPropagation(){stopped=true}}); assert(stopped); assert.strictEqual(removed,'/two/beta/dev');
items[1].find(e=>e.className==='sb-pin')[0].onclick({stopPropagation(){}}); assert(favorites.includes('/two/beta/dev'));
lastPanels.known_projects.push('/a/constructor', '/b/constructor'); renderSidebarList();
assert.deepStrictEqual(list.find(e=>e.className==='sb-name').map(e=>e.textContent).slice(-2),['constructora','constructorb']);
sidebarQuery='beta'; renderSidebarList(); items=list.find(e=>e.className.startsWith('sb-item'));
assert.strictEqual(items.length,1); assert.strictEqual(items[0].find(e=>e.className==='sb-name')[0].textContent,'devbeta');
sidebarQuery=''; favorites=['/wt-one']; recents={'/wt-two':10}; sidebarOpen={}; sidebarLastActive=null;
lastPanels={known_projects:['/repo','/wt-one','/wt-two'], project_dir:'/wt-one', project_groups:{}, project_repos:{'/repo':'/repo','/wt-one':'/repo','/wt-two':'/repo'}};
renderSidebarList(); items=list.find(e=>e.className.startsWith('sb-item'));
assert.strictEqual(items.length,3); assert(items[0].className.includes('pinned')); assert(items[1].className.includes('active'));
assert.strictEqual(items[0].find(e=>e.className==='sb-fold')[0]['aria-expanded'],'true');
items[0].onclick(); assert.strictEqual(picked,'/repo');
items[2].onclick(); assert.strictEqual(picked,'/wt-two');
items[0].find(e=>e.className==='sb-fold')[0].onclick({stopPropagation(){}});
items=list.find(e=>e.className.startsWith('sb-item')); assert.strictEqual(items.length,1);
assert(items[0].className.includes('active') && items[0]['aria-current'] === 'location');
items[0].find(e=>e.className==='sb-fold')[0].onclick({stopPropagation(){}});
items=list.find(e=>e.className.startsWith('sb-item')); assert(!items[0].className.includes('active') && items[1].className.includes('active'));
sidebarQuery='wt-two'; renderSidebarList(); items=list.find(e=>e.className.startsWith('sb-item'));
assert.strictEqual(items.length,2); assert.strictEqual(items[1].title,'/wt-two');
sidebarQuery=''; sidebarOpen={'/repo':true}; sidebarLastActive=null;
lastPanels={known_projects:['/repo','/a/dev','/b/dev'],project_dir:'/repo',project_groups:{},project_repos:{'/repo':'/repo','/a/dev':'/repo','/b/dev':'/repo'}};
renderSidebarList(); items=list.find(e=>e.className.includes('sb-child'));
assert.deepStrictEqual(items.map(e=>e.find(x=>x.className==='sb-name')[0].textContent),['a / dev','b / dev']);
sidebarQuery=''; sidebarOpen={}; sidebarLastActive=null; favorites=[]; recents={'/wt-two':10};
lastPanels={known_projects:['/wt-one','/wt-two'], project_dir:'/other', project_groups:{}, project_repos:{'/wt-one':'/repo','/wt-two':'/repo'}};
renderSidebarList(); items=list.find(e=>e.className.startsWith('sb-item')); items[0].onclick(); assert.strictEqual(picked,'/wt-two');
(async()=>{
 const remove=items[0].find(e=>e.className==='sb-pin sb-rm')[0];
 await remove.onclick({stopPropagation(){}}); assert.deepStrictEqual(removeCalls,[]); assert.strictEqual(confirms[0],'remove 2');
 allowRemove=true; await remove.onclick({stopPropagation(){}}); assert.deepStrictEqual(removeCalls,['/wt-one','/wt-two']);
})().catch(e=>{console.error(e);process.exit(1)});
"""
    result = subprocess.run([shutil.which("node"), "-"], input=with_page_helpers(script), capture_output=True, text=True)
    assert result.returncode == 0, f"폴더 이름 표시 검사 실패:\n{result.stderr}"


def check_periodic_tick(js):
    tick = js[js.index("async function tick(){"):js.index("// 갱신 주기는")]
    periodic = js[js.index("async function periodicTick(){"):js.index("function applyPeriod(){")]
    status = js[js.index("function renderRefreshStatus(){"):js.index("let lastState =")]
    assert "setInterval(periodicTick, period * 1000)" in js
    script = r"""
const assert = require('assert');
let polling=true, stateRequest=0, lastStateResponse=0, lastState=null, lastStateUrl='', current='/one';
let refreshFailures=0; const banner={hidden:true,textContent:''}, damaged={hidden:true,textContent:''}, timeLabel={};
const document={getElementById:id=>id==='damagedStatus'?damaged:id==='tsText'?timeLabel:banner}, t=()=>({updated:'updated ',refresh_disconnected:'reconnecting', damaged_file:(p,b)=>p+' '+(b||'no copy')});
let lastTokens,lastLoad,lastInstructions; const stateInFlight=new Map(); const stateUrl=()=>current;
const timers=new Map(); let timerId=0;
const setTimeout=(fn,ms)=>{ assert.strictEqual(ms,60000); const id=++timerId; timers.set(id,fn); return id; };
const clearTimeout=id=>timers.delete(id);
const queued=[]; const fetch=(url,opts)=>new Promise((resolve,reject)=>{ queued.push({url,resolve,reject}); opts?.signal?.addEventListener('abort',()=>reject(Object.assign(new Error('aborted'),{name:'AbortError'}))); });
const renderUpdate=()=>{},renderOldService=()=>{},renderHeadline=()=>{},renderFeedback=()=>{},renderSidebar=()=>{},renderTopBar=()=>{},renderOnboarding=()=>{},paintBody=()=>{},wtbToastApprovals=()=>{};
const selectedProject=''; const data={ts:1, panels:[]};
""" + status + tick + periodic + r"""
(async()=>{
 // 두 가지 이유 중 하나만 풀려도 주기 갱신은 계속 멈춘다.
 pausePolling('content'); pausePolling('action'); await periodicTick(); assert.strictEqual(queued.length,0);
 resumePolling('action'); await periodicTick(); assert.strictEqual(queued.length,0);
 resumePolling('content');
 const removed={nodeType:1,isConnected:false}; pausePolling(removed); prunePollingPauses(); assert(!pollingPauses.has(removed));
 const first=periodicTick(); const skipped=periodicTick(); assert.strictEqual(queued.length,1); await skipped;
 const direct=tick(); assert.strictEqual(queued.length,2);
 current='/two'; const other=periodicTick(); assert.strictEqual(queued.length,3);
 queued[2].resolve({ok:true,json:async()=>data}); await other;
 queued[0].resolve({ok:true,json:async()=>data}); queued[1].resolve({ok:true,json:async()=>data}); await Promise.all([first,direct]);
 assert.strictEqual(lastStateUrl,'/two'); assert.strictEqual(stateInFlight.size,0);
 const failed=periodicTick(); assert.strictEqual(queued.length,4); queued[3].reject(new Error('network')); await failed;
 assert.strictEqual(stateInFlight.size,0); const retry=periodicTick(); assert.strictEqual(queued.length,5);
 queued[4].resolve({ok:true,json:async()=>data}); await retry; assert.strictEqual(stateInFlight.size,0);
 // S6: 응답하지 않는 요청이 60초 뒤 정리되어 다음 주기에 다시 요청한다.
 const stalled=periodicTick(); assert.strictEqual(queued.length,6); assert.strictEqual(timers.size,1);
 [...timers.values()][0](); await stalled; assert.strictEqual(stateInFlight.size,0); assert.strictEqual(timers.size,0); assert(banner.hidden);
 const afterTimeout=periodicTick(); assert.strictEqual(queued.length,7); queued[6].resolve({ok:false}); await afterTimeout;
 assert(!banner.hidden && banner.textContent==='reconnecting');
 const invalid=periodicTick(); queued[7].resolve({ok:true,json:async()=>{throw Error('bad json')}}); await invalid; assert(!banner.hidden);
 const recovered=periodicTick(); queued[8].resolve({ok:true,json:async()=>data}); await recovered; assert(banner.hidden);
 const beforeTime=timeLabel.textContent; data.ts=10000; const later=periodicTick(); queued[9].resolve({ok:true,json:async()=>data}); await later; assert.notStrictEqual(timeLabel.textContent,beforeTime);
 renderDamagedFiles({damaged_files:['/bad'],damaged_backups:{'/bad':'/backup'}}); assert(!damaged.hidden && damaged.textContent.includes('/backup'));
 renderDamagedFiles({damaged_files:[]}); assert(damaged.hidden);
})().catch(e=>{console.error(e);process.exit(1)});
"""
    result = subprocess.run([shutil.which('node'), '-'], input=with_page_helpers(script), capture_output=True, text=True)
    assert result.returncode == 0, f"주기 갱신 검사 실패:\n{result.stderr}"


def check_run_action(js):
    code = js[js.index('function showActionError('):js.index('async function forgetProject(')]
    script = r"""
const assert = require('assert'); let notice, ticks=0;
const document={activeElement:null,createElement:()=>({setAttribute(k,v){this[k]=v},remove(){}})};
const t=()=>({action_failed:'다시 시도',error:'오류'}),tick=async()=>{ticks++};
const button={disabled:false,classList:{add(){},remove(){}},after(node){notice=node}};
const alert=()=>{throw Error('unexpected alert')};
""" + code + r"""
(async()=>{
  const first={}; rememberDetails(first,'group:/p'); first.open=true; first.ontoggle();
  const redrawn={}; rememberDetails(redrawn,'group:/p'); assert(redrawn.open);
  pausePolling('open-content');
  assert.strictEqual(await runAction(button,async()=>({ok:false,error:'server detail'})),false);
  assert.strictEqual(notice.role,'alert'); assert.strictEqual(notice.textContent,'다시 시도'); assert(notice.title.includes('server detail'));
  assert(!button.disabled && ticks===0 && pollingPauses.has('open-content')); resumePolling('open-content');
  assert.strictEqual(await runAction(button,async()=>({ok:true})),true); assert.strictEqual(ticks,1);
})().catch(e=>{console.error(e);process.exit(1)});
"""
    result = subprocess.run([shutil.which('node'), '-'], input=with_page_helpers(script), capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def check_content_pause(js):
    code = js[js.index('async function showContent('):js.index('async function toggle(')]
    script = r"""
const assert=require('assert'), contentCache={}, t=()=>({loading:'loading',error:'failed'});
const fetch=async()=>{throw Error('offline')};
const classes=new Set(), box={classList:{contains:x=>classes.has(x),add:x=>classes.add(x),remove:x=>classes.delete(x)}};
""" + code + r"""
(async()=>{pausePolling('other'); await showContent('/file',box,null);
assert(!pollingPauses.has(box) && pollingPauses.has('other')); assert.strictEqual(box.textContent,'failed');
resumePolling('other'); assert.strictEqual(pollingPauses.size,0);})().catch(e=>{console.error(e);process.exit(1)});
"""
    result = subprocess.run([shutil.which('node'), '-'], input=with_page_helpers(script), capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def check_action_timeout(js):
    code = js[js.index('async function fetchTimed('):js.index('async function forgetProject(')]
    script = r"""
const assert=require('assert'); let timer, notice;
const setTimeout=(fn,ms)=>{assert.strictEqual(ms,60000);timer=fn;return 1}, clearTimeout=()=>{};
const fetch=(url,opt)=>new Promise((resolve,reject)=>opt.signal.addEventListener('abort',()=>reject(Error('timeout'))));
const document={activeElement:null,createElement:()=>({setAttribute(k,v){this[k]=v}})};
const t=()=>({action_failed:'failed',error:'error'}), tick=async()=>{};
const button={disabled:false,classList:{add(){},remove(){}},after(n){notice=n}};
""" + code + r"""
(async()=>{const pending=runAction(button,()=>postJSON('/api/toggle',{})); timer(); assert.strictEqual(await pending,false);
assert.strictEqual(pollingPauses.size,0); assert(!button.disabled && notice.role==='alert');
const manifest=fetchTimed('/manifest.json',{},r=>r.ok); timer(); await assert.rejects(manifest);
const content=fetchTimed('/api/content?path=x',{},r=>r.json()); timer(); await assert.rejects(content);
})().catch(e=>{console.error(e);process.exit(1)});
"""
    result = subprocess.run([shutil.which('node'), '-'], input=with_page_helpers(script), capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def check_tab_click(js):
    """탭을 누르면 서버 응답을 기다리지 않고 그 탭 본문이 바로 그려진다(#49).
    그룹 -> 스킬 -> 지침 순서로 누르고, 응답이 안 온 상태에서 본문을 본다."""
    pieces = js[js.index("function selectTab"):js.index("function renderTabs")]
    pieces += js[js.index("let stateRequest"):js.index("\n}\n", js.index("async function tick()")) + 3]
    pieces += js[js.index("function openSkillSetup"):js.index("function setupActionButton")]
    script = r"""
const assert = require('assert');
class El { constructor(){ this.children = []; this.dataset = {}; this._text = ''; }
  appendChild(c){ this.children.push(c); return c; }
  set innerHTML(v){ this.children = []; } set textContent(v){ this._text = String(v); }
  get textContent(){ return this._text + this.children.map(c => c.textContent).join(''); }
  querySelector(){ return null; } contains(){ return false; } }
const els = {}, app = new El();
const sbList = new El(); els.sidebar = new El(); els.sidebar.querySelector = () => sbList;
const document = { activeElement: null, createElement: () => new El(), getElementById: id => id === 'app' ? app : (els[id] = els[id] || new El()) };
const localStorage = {setItem(){}, removeItem(k){ removed = k; }};
let removed, onboardingOpen, shown;
const gcEl = (tag, cls, value) => { const e = new El(); e.tag = tag; e.className = cls; if(value) e.textContent = value; return e; };
const T = {en: {updated: '', usage: () => '', loading: 'Loading…', ob_settings: 'Settings', ob_show:'Show again', ob_installed:'Connected', ob_observe_on:'Recording on', ob_stage_off:'Stage off', ob_stage_command:'Command missing', settings_agents:'Agent status', settings_agent:'Agent', ob_hook:'Connection', settings_activity:'Activity recording', settings_stage:'Stage reminders', settings_stage_na:'Stage recording not supported'}}; let lang = 'en'; const t = () => T.en;
let activeTab = 'Groups', polling = true, lastTokens, lastLoad, lastInstructions, currentProjectDir = '', selectedProject = '', ovEventsOpen = false, openActivityConnection = null, savedSetup = null;
const setupSharingOpen = new Set(); let setupTarget = null;
const stateUrl = () => '/s', overviewGroupState = () => '', drawPanel = (c, p) => { c.textContent = p.title; };
const renderTopBar = () => {}, renderTabs = () => {}, renderHeadline = () => {}, renderUpdate = () => {}, renderOldService = () => {};
const renderFeedback = () => {}, renderSidebar = () => {}, rerender = () => {}, wtbToastApprovals = () => {}, renderOnboarding = (d, force) => { shown = [d, force]; };
const TITLES = ['Groups', 'Skills (who can see them)', 'Instructions & agents (read-only)'];
const state = {ts: 1, proc: {}, onboarding: {complete:true}, panels: TITLES.map(title => ({title, project_dir: '/p'}))};
let hold = null;
// 응답 대기 자체를 검사하므로 타이머가 시험 프로세스를 붙잡지 않게 한다.
const setTimeout = (fn, ms) => { const timer = globalThis.setTimeout(fn, ms); timer.unref(); return timer; };
const fetch = () => hold ? hold : Promise.resolve({ok:true, json: async () => state});
""" + pieces + r"""
(async () => {
  showLoading();
  assert.strictEqual(app.textContent, 'Loading…', 'placeholder before the first state');
  assert.strictEqual(sbList.textContent, 'Loading…');
  await tick();
  assert.strictEqual(app.textContent, 'Groups', 'placeholder is gone once the body is painted');
  const firstNode = app.children[0]; paintBody(state, false);
  assert.strictEqual(app.children[0], firstNode, '같은 그룹 응답은 기존 노드를 유지한다');
  hold = new Promise(() => {});  // 서버 응답이 오래 걸리는 상황
  tick();
  const preview={nodeType:1,isConnected:true,classList:{remove(x){this.removed=x}}}; pausePolling(preview);
  selectTab(TITLES[1]);
  assert(!pollingPauses.has(preview) && preview.classList.removed==='open');
  assert.strictEqual(app.textContent, TITLES[1], 'tab click must paint its own body at once');
  selectTab(TITLES[2]);
  assert.strictEqual(app.textContent, TITLES[2]);
  openSkillSetup('/p', 'g', 'n', {kind: 'share'}) ;
  currentProjectDir = '/p'; openSkillSetup('/p', 'g', 'n', {kind: 'share'});
  assert.strictEqual(activeTab, TITLES[1], 'skill setup is drawn on the Skills tab');
  assert.strictEqual(app.textContent, TITLES[1]);
  selectTab('Settings'); const settingsNode=app.children[0]; state.onboarding={complete:false,agents:[{id:'claude',name:'Claude',hook:'installed',enabled:true,stage_requests:{enabled:false,reason:'command'}}]}; paintBody(state,false);
  assert(app.textContent.includes('Agent statusAgentConnectionActivity recordingStage reminders'));
  assert(app.textContent.includes('ClaudeConnectedRecording onStage offCommand missing'));
  assert.strictEqual(app.children[0].children[3].children[0].tag, 'table');
  const row = app.children[0].children[3].children[0].children[1].children[0];
  assert.strictEqual(row.children[1].children[0].className, 'gc-pill ok');
  assert.strictEqual(row.children[2].children[0].className, 'gc-pill ok');
  assert.strictEqual(row.children[3].children[0].className, 'gc-pill off');
  state.onboarding.agents.push({id:'agy',name:'Antigravity',hook:'unknown',enabled:null}); paintBody(state,false);
  const other = app.children[0].children[3].children[0].children[1].children[1];
  assert.strictEqual(other.children[3].children[0].textContent, '—');
  assert.strictEqual(other.children[3].children[0].title, 'Stage recording not supported');
  assert.notStrictEqual(app.children[0],settingsNode); app.children[0].children[1].onclick();
  assert.strictEqual(removed, 'agent-hud-onboarding-hidden');
  assert.strictEqual(onboardingOpen, true); assert.deepStrictEqual(shown, [state.onboarding, true]);
})().catch(e => { console.error(e); process.exit(1); });
"""
    r = subprocess.run([shutil.which("node"), "-"], input=with_page_helpers(script), capture_output=True, text=True)
    assert r.returncode == 0, f"탭 클릭 검사 실패:\n{r.stderr}"


def check_project_preview(js):
    code = js[js.index('function chooseProject('):js.index('function baseName(')]
    script = r"""
const assert=require('assert'); let selectedProject='/old', recents={}, refreshed=0;
const localStorage={setItem(){}}; const clearPreviousOverview=()=>{}, rerender=()=>refreshed++;
""" + code + r"""
const box={nodeType:1,isConnected:true,classList:{remove(x){this.closed=x}}};
pausePolling(box); pausePolling('action'); chooseProject('/new');
assert(!pollingPauses.has(box) && pollingPauses.has('action') && box.classList.closed==='open');
assert.strictEqual(selectedProject,'/new'); assert.strictEqual(refreshed,1);
"""
    result = subprocess.run([shutil.which('node'), '-'], input=with_page_helpers(script), capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def check_agy_approval_dialog(js):
    """Tracked files each require approval before the visible apply action."""
    function = js[js.index("function agyReason("):js.index("async function assignSet(")]
    script = r"""
const assert = require('assert');
class El {
  constructor(tag){ this.tag=tag; this.children=[]; this.className=''; this._text=''; this.checked=false; this.disabled=false; }
  set textContent(x){this._text=String(x)} get textContent(){return this._text+this.children.map(x=>x.textContent).join('')}
  appendChild(x){this.children.push(x); return x} append(...xs){this.children.push(...xs)}
  setAttribute(){} focus(){} remove(){this.removed=true}
  find(fn, out=[]){for(const x of this.children){if(fn(x))out.push(x); x.find(fn,out)} return out}
}
const document = {body:new El('body'), createElement:t=>new El(t), createTextNode:s=>{const x=new El('#text');x.textContent=s;return x}};
const text = {agy_preview_title:'Review', agy_stop_preview_title:'Review before stopping', agy_exclude_key:'Excluded names', codex_settings_change:'Codex settings', codex_trust_warning:'Trust needed', codex_enable_choice:'User disabled', agy_added:'Added', agy_new_file:'New file', agy_diff_title:'Full file diff', agy_format_label:'Line endings', agy_file_absent:'Absent', agy_final_newline:'final newline', agy_no_final_newline:'no final newline',
  agy_tracked_warning:'Team-managed file · this change will appear in Git diff', agy_tracked_approve:'Approve this file',
  agy_invalid_json:'Invalid JSON', agy_global_off:'Disabled globally', agy_no_file_changes:'No Antigravity files change', agy_skipped_blocked:'agy skipped; Claude can still apply', agy_same_name:'All copies would be hidden; HUD leaves this name visible', agy_worktrees:'Affected worktrees', agy_recovery_note:'Recovery needed', agy_ownership_recovery_note:'Ownership will be relinquished and files remain unchanged', agy_recovery_approve:'Approve recovery', agy_cancel:'Cancel', set_apply:'Apply', set_clear:'Stop applying', error:'Error'};
const t = () => text;
""" + function + r"""
(async () => {
  const file = path => ({path, current:[], value:['x'], added:['x'], reasons:[], diff:['--- before','+++ after',' "other": 1','- old','+ new'], diff_format:{before:{line_endings:'CRLF',final_newline:false},after:{line_endings:'LF',final_newline:true}}, tracked_approval_required:true, approval_required:true});
  Object.assign(text, {summary_title:'Expected', summary_changed:'changed', summary_unchanged:'unchanged', summary_check:'check', summary_blocked:'blocked', summary_codex_keys:n=>`${n} keys`, summary_protected:n=>`${n} protected`, summary_claude:(n,m,c)=>`Claude ${n} ${m} ${c}`, summary_codex:c=>`Codex ${c}`, summary_agy:(n,paths,count,names)=>`agy ${n} ${paths} ${count} ${names}`, group_state_cmd:'needs a launch command'});
  const sampleSummary={claude:{skills:1,excluded:2,settings_change:true},codex:{changed:true,keys:1,protected:[],trust:'trusted',command_required:true},agy:{files:['.agents/skills.json'],names:['other']}};
  const expected = agentPreviewSummary({summary:sampleSummary});
  assert(expected.includes('Claude 1 2 changed') && expected.includes('Codex 1 keys') && expected.includes('needs a launch command') && expected.includes('other'));
  const result = {ok:true, preview:{project:'/p', fingerprint:'hash', summary:sampleSummary, plan:{files:[file('one'),file('two')]}, affected_worktrees:{one:['/p','/other']}, conflicts:[{name:'same',selected:'/selected',sources:['/outside']}], agy_plugins:{candidates:[],warnings:[]}}};
  const pending = agyApprovalDialog(result, 'project');
  const root = document.body.children[0];
  assert(root.textContent.includes(expected));
  const apply = root.find(x=>x.tag==='button' && x.textContent==='Apply')[0];
  const boxes = root.find(x=>x.tag==='input');
  assert(root.textContent.includes(text.agy_tracked_warning));
  assert(root.find(x=>x.tag==='details').length === 2 && root.textContent.includes('"other": 1') && root.textContent.includes('CRLF · no final newline'));
  assert(root.find(x=>x.className==='agy-diff-add')[0].textContent === '+ new' && root.find(x=>x.className==='agy-diff-remove')[0].textContent === '- old');
  assert(!root.textContent.includes('Added:'));
  assert(root.textContent.includes('/p, /other') && root.textContent.includes('/selected, /outside') && root.textContent.includes(text.agy_same_name));
  assert.strictEqual(apply.disabled,true); boxes[0].checked=true; boxes[0].onchange(); assert.strictEqual(apply.disabled,true);
  boxes[1].checked=true; boxes[1].onchange(); assert.strictEqual(apply.disabled,false); apply.onclick();
  assert.deepStrictEqual(await pending, {agy_approval:{project:'/p',fingerprint:'hash',files:['one','two']}});
  const pendingRecovery = agyApprovalDialog({ok:false,error:'pending',recovery:{project:'/p',fingerprint:'recover',paths:['one']}}, 'project');
  const recovery = document.body.children[1], applyRecovery = recovery.find(x=>x.tag==='button'&&x.textContent==='Apply')[0];
  const recoveryBox = recovery.find(x=>x.tag==='input')[0];
  assert(recovery.textContent.includes('Recovery needed')); assert.strictEqual(applyRecovery.disabled,true);
  recoveryBox.checked=true; recoveryBox.onchange(); applyRecovery.onclick();
  assert.deepStrictEqual(await pendingRecovery,{agy_approval:{project:'/p',fingerprint:'recover',files:['one']}});
  const repo = agyApprovalDialog({ok:false,previews:{'/good':{ok:true,preview:{project:'/good',fingerprint:'ok',plan:{files:[]}}},
    '/bad':{ok:true,preview:{project:'/bad',fingerprint:'bad',plan:{files:[{path:'broken',blocked:'broken: invalid JSON'}]}}}}},'repo');
  const repoRoot = document.body.children[2], repoApply = repoRoot.find(x=>x.tag==='button'&&x.textContent==='Apply')[0];
  assert(repoRoot.textContent.includes('Invalid JSON') && repoRoot.textContent.includes('agy skipped; Claude can still apply')); assert.strictEqual(repoApply.disabled,false); repoApply.onclick();
  assert.deepStrictEqual(await repo,{agy_approvals:{'/good':{project:'/good',fingerprint:'ok',files:[]},'/bad':{project:'/bad',fingerprint:'bad',files:[]}}});
  const identity = agyApprovalDialog({ok:false,recovery:{project:'/p',fingerprint:'identity',paths:['one'],ownership_release:true}},'project');
  const identityRoot = document.body.children[3], identityApply = identityRoot.find(x=>x.tag==='button'&&x.textContent==='Apply')[0];
  assert(identityRoot.textContent.includes('Ownership will be relinquished and files remain unchanged'));
  assert.strictEqual(identityApply.disabled,true);
  const identityBox=identityRoot.find(x=>x.tag==='input')[0]; identityBox.checked=true; identityBox.onchange(); identityApply.onclick();
  assert.deepStrictEqual(await identity,{agy_approval:{project:'/p',fingerprint:'identity',files:['one']}});
  const noChanges = agyApprovalDialog({ok:true,preview:{project:'/p',fingerprint:'none',plan:{files:[{path:'.agents/skills.json',current:['x'],value:['x'],approval_required:false}]}}},'project');
  const noChangesRoot = document.body.children[4], noChangesApply = noChangesRoot.find(x=>x.tag==='button' && x.textContent==='Apply')[0];
  assert(noChangesRoot.textContent.includes('No Antigravity files change') && !noChangesApply.disabled);
  assert(!noChangesRoot.textContent.includes('.agents/skills.json'));
  noChangesApply.onclick(); assert.deepStrictEqual(await noChanges,{agy_approval:{project:'/p',fingerprint:'none',files:[]}});
  const codexFile = {...file('.codex/config.toml'), agent:'codex', current:[{key:['skills','bundled','enabled'],before:true,after:false}], value:[{key:['skills','bundled','enabled'],before:true,after:false}]};
  const protectedCodex={trust:'unknown',selection:['plug@m'],approved_enable:[],inventory:{candidates:[{id:'plug@m',user_enabled:false,reason:''}]}};
  const mixed = agyApprovalDialog({ok:true,preview:{project:'/p',fingerprint:'mixed',codex:protectedCodex,plan:{files:[{path:'broken',blocked:'broken'},codexFile]}}},'project');
  const mixedRoot=document.body.children[5], mixedApply=mixedRoot.find(x=>x.tag==='button'&&x.textContent==='Apply')[0], mixedBox=mixedRoot.find(x=>x.tag==='input')[0];
  assert(mixedRoot.textContent.includes('Codex settings') && mixedRoot.textContent.includes('Trust needed') && mixedRoot.textContent.includes('User disabled'));
  assert(mixedRoot.textContent.includes('"value":true') && mixedRoot.textContent.includes('"value":false'));
  assert.strictEqual(mixedRoot.find(x=>x.tag==='input')[1].checked,false);
  assert.strictEqual(mixedApply.disabled,true); mixedBox.checked=true; mixedBox.onchange(); mixedApply.onclick();
  assert.deepStrictEqual(await mixed,{agy_approval:{project:'/p',fingerprint:'mixed',files:['.codex/config.toml']}});
  const choose = agyApprovalDialog({ok:true,preview:{project:'/p',fingerprint:'mixed',codex:protectedCodex,plan:{files:[]}}},'project');
  const chooseBox=document.body.children[6].find(x=>x.tag==='input')[0];
  assert.strictEqual(chooseBox.checked,false); chooseBox.checked=true; chooseBox.onchange();
  assert.deepStrictEqual(await choose,{repreview:{project:'/p',enabled:['plug@m']}});
  const reviewed = agyApprovalDialog({ok:true,preview:{project:'/p',fingerprint:'new',codex:{...protectedCodex,approved_enable:['plug@m']},plan:{files:[codexFile]}}},'project');
  const reviewedRoot=document.body.children[7], reviewedBoxes=reviewedRoot.find(x=>x.tag==='input');
  const reviewedApply=reviewedRoot.find(x=>x.tag==='button'&&x.textContent==='Apply')[0];
  assert.strictEqual(reviewedBoxes[1].checked,true); assert.strictEqual(reviewedApply.disabled,true);
  reviewedBoxes[0].checked=true; reviewedBoxes[0].onchange(); reviewedApply.onclick();
  assert.deepStrictEqual(await reviewed,{agy_approval:{project:'/p',fingerprint:'new',files:['.codex/config.toml'],codex_enable:['plug@m']}});
  const stop = agyApprovalDialog({ok:true,preview:{project:'/p',fingerprint:'off',plan:{files:[]}}},'project',true);
  const stopRoot=document.body.children[8], stopButton=stopRoot.find(x=>x.tag==='button'&&x.textContent==='Stop applying')[0];
  assert(stopRoot.textContent.includes('Review before stopping')); stopButton.onclick();
  assert.deepStrictEqual(await stop,{agy_approval:{project:'/p',fingerprint:'off',files:[]}});
})().catch(e=>{console.error(e);process.exit(1)});
"""
    result = subprocess.run([shutil.which("node"), "-"], input=with_page_helpers(script), capture_output=True, text=True)
    assert result.returncode == 0, f"agy 승인 창 검사 실패:\n{result.stderr}"


def check_first_confirmation_preview(js):
    """The first confirmation waits for the same summary shown by the review dialog."""
    functions = js[js.index('function agentPreviewSummary('):js.index('// 피드백은 GitHub Issues')]
    script = r"""
const assert = require('assert');
let polling=true, currentProjectDir='/p', messages=[], requests=[], releasePreview, text={agy_loading:'Loading', assign_failed:'Failed', error:'Error',
 summary_title:'Expected', summary_changed:'changed', summary_unchanged:'unchanged', summary_check:'check', summary_blocked:'blocked',
 summary_codex_keys:n=>`${n} keys`, summary_protected:n=>`${n} protected`, summary_claude:(n,m,c)=>`Claude ${n} ${m} ${c}`,
 summary_codex:c=>`Codex ${c}`, summary_agy:(n,p,c,names)=>`agy ${n} ${p} ${c} ${names}`, group_state_cmd:'needs a launch command'};
const t=()=>text, alert=message=>{throw Error(message)}, tick=async()=>{}, confirm=message=>{messages.push(message);return true};
const postJSON=async (url, body)=>{ requests.push(url); if(url==='/api/activate') return {ok:true};
  await new Promise(resolve => { releasePreview=resolve; });
  return {ok:true,preview:{project:'/p',fingerprint:'h',summary:{claude:{skills:1,excluded:0,settings_change:false},codex:{changed:false,keys:0,protected:[],trust:'trusted',command_required:true},agy:{files:['.agents/skills.json'],names:['other']}},plan:{files:[]}}}; };
""" + functions + r"""
agyApprovalDialog=async()=>({agy_approval:{project:'/p',fingerprint:'h',files:[]}});
(async()=>{let btn={classList:{add(){},remove(){}},textContent:''}; const pending=assignSet('work',btn,undefined,undefined,'1/2');
assert.strictEqual(btn.textContent,'Loading'); assert.strictEqual(messages.length,0); releasePreview(); await pending;
assert.deepStrictEqual(requests,['/api/agy-preview','/api/activate']); assert(messages[0].includes('1/2') && messages[0].includes('Expected') && messages[0].includes('other') && messages[0].includes('needs a launch command'));
})().catch(e=>{console.error(e);process.exit(1)});
"""
    result = subprocess.run([shutil.which('node'), '-'], input=with_page_helpers(script), capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def check_summary_languages(js):
    """Both translations display the same plan facts."""
    table = re.search(r"const T = \{.*?\n\};", js, re.S).group(0)
    fn = js[js.index('function agentPreviewSummary('):js.index('// Show the server', js.index('function agentPreviewSummary('))]
    script = table + "\nlet lang='en'; const t=()=>T[lang];\n" + fn + r"""
const assert=require('assert'); const p={summary:{claude:{skills:2,excluded:1,settings_change:false},codex:{changed:true,keys:3,blocked:null,protected:[],trust:'trusted',command_required:true},agy:{files:['.agents/skills.json'],names:['outside']}}};
let en=agentPreviewSummary(p); assert(en.includes('Expected') && en.includes('needs a launch command') && en.includes('outside'));
assert(en.includes('1 file changes') && en.includes(T.en.group_state_auto));
p.summary.agy.files=['one','two']; p.summary.tracked_files=['one']; en=agentPreviewSummary(p);
assert(en.includes('2 files change') && en.includes('next screen') && agentPreviewSummary(p,true).includes('approve each below'));
lang='ko'; let ko=agentPreviewSummary(p); assert(ko.includes('예상') && ko.includes('실행 명령 필요') && ko.includes('outside'));
assert(ko.includes(T.ko.group_state_auto) && ko.includes('팀이 커밋하는 파일') && ko.includes('다음 창에서'));
p.summary.stopping=true; let stopKo=agentPreviewSummary(p); assert(stopKo.includes('해제하면') && !stopKo.includes('실행 명령 필요'));
lang='en'; let stopEn=agentPreviewSummary(p); assert(stopEn.includes('Expected results if you stop') && !stopEn.includes('needs a launch command'));
"""
    result = subprocess.run([shutil.which('node'), '-'], input=with_page_helpers(script), capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def check_agy_plugin_editor(js):
    """The UI distinguishes unmanaged plugins from an explicit empty selection."""
    function = js[js.index("async function editAgyPlugins("):js.index("function renderGroupCard(")]
    script = r"""
const assert=require('assert');
class El {constructor(tag){this.tag=tag;this.children=[];this.className='';this._text='';this.checked=false;this.disabled=false}
set textContent(x){this._text=String(x)} get textContent(){return this._text+this.children.map(x=>x.textContent).join('')}
appendChild(x){this.children.push(x);return x} append(...xs){this.children.push(...xs)} setAttribute(){} focus(){} remove(){}
find(fn,out=[]){for(const x of this.children){if(fn(x))out.push(x);x.find(fn,out)}return out}}
const document={body:new El('body'),createElement:t=>new El(t),createTextNode:s=>{const x=new El('#text');x.textContent=s;return x}};
const text={agy_plugins_title:'Plugins',agy_plugins_unmanaged:'Unmanaged',agy_plugins_empty:'Clear all',codex_plugins_title:'Codex plugins',codex_plugins_unmanaged:'Unmanaged Codex',codex_plugins_empty:'Clear Codex',agy_global_off:'Off',
  agy_cancel:'Cancel',agy_plugins_save:'Save',group_update_failed:'Failed',error:'Error'};
const t=()=>text; let currentProjectDir='/p', sent=null; const alert=()=>{}; const tick=async()=>{};
const postJSON=async(path,data)=>{if(path==='/api/agy-preview')return {ok:true,preview:{agy_plugins:{candidates:[{name:'plug',disabled:false}],warnings:[]},codex:{inventory:{candidates:[{id:'plug@m',user_enabled:false,reason:''}]},warnings:[]}}};sent=data;return {ok:true}};
""" + function + r"""
(async()=>{
  await editAgyPlugins({name:'work',agy_plugins:null});
  const root=document.body.children[0], inputs=root.find(x=>x.tag==='input');
  assert.strictEqual(inputs[0].checked,true); assert.strictEqual(inputs[1].disabled,true);
  inputs[0].checked=false; inputs[0].onchange(); assert.strictEqual(inputs[1].disabled,false);
  await root.find(x=>x.tag==='button'&&x.textContent==='Save')[0].onclick();
  assert.deepStrictEqual(sent.agy_plugins,[]);
  await editCodexPlugins({name:'work',codex_plugins:null});
  const cx=document.body.children[1], cxInputs=cx.find(x=>x.tag==='input');
  assert.strictEqual(cxInputs[0].checked,true); assert.strictEqual(cxInputs[1].disabled,true);
  cxInputs[0].checked=false; cxInputs[0].onchange(); cxInputs[1].checked=true;
  await cx.find(x=>x.tag==='button'&&x.textContent==='Save')[0].onclick();
  assert.deepStrictEqual(sent.codex_plugins,['plug@m']);
})().catch(e=>{console.error(e);process.exit(1)});
"""
    result = subprocess.run([shutil.which("node"), "-"], input=with_page_helpers(script), capture_output=True, text=True)
    assert result.returncode == 0, f"agy 플러그인 선택 검사 실패:\n{result.stderr}"


def check_first_group_picker(js):
    """A3 단계 4: choose a listed skill by button or type a different name."""
    function = js[js.index('function chooseFirstGroupMember('):js.index('function renderGroupsTab(')]
    script = r"""
const assert=require('assert');
class El {constructor(tag){this.tag=tag;this.children=[];this._text='';this.value=''}
set textContent(x){this._text=String(x)} get textContent(){return this._text+this.children.map(x=>x.textContent).join('')}
appendChild(x){this.children.push(x);return x} append(...xs){this.children.push(...xs)} setAttribute(){} focus(){} remove(){}
find(fn,out=[]){for(const x of this.children){if(fn(x))out.push(x);x.find(fn,out)}return out}}
const document={body:new El('body'),createElement:t=>new El(t)};
const gcEl=(tag,cls,text)=>{const e=document.createElement(tag); if(text!==undefined)e.textContent=text; return e};
const t=()=>({new_group_first_prompt:'Choose or type',new_group_type:'Name',new_group_continue:'Continue',new_group_blank:'Start with instructions',agy_cancel:'Cancel'});
""" + function + r"""
(async()=>{
  const first=chooseFirstGroupMember(['plug'],['review-helper']);
  const root=document.body.children[0]; root.find(x=>x.tag==='button'&&x.textContent==='review-helper')[0].onclick();
  assert.strictEqual(await first,'review-helper');
  const second=chooseFirstGroupMember([],[]); const next=document.body.children[1];
  next.find(x=>x.tag==='input')[0].value='typed'; next.find(x=>x.tag==='button'&&x.textContent==='Continue')[0].onclick();
  assert.strictEqual(await second,'typed');
})().catch(e=>{console.error(e);process.exit(1)});
"""
    result = subprocess.run([shutil.which('node'), '-'], input=with_page_helpers(script), capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def check_group_add_dialog(js):
    table = re.search(r"const T = \{.*?\n\};", js, re.S).group(0)
    groups = js[js.index('function groupAddSelect('):js.index('\nasync function editAgyPlugins')]
    script = r"""
const assert = require('assert');
class El {
 constructor(tag){ this.tag=tag; this.children=[]; this.dataset={}; this.className=''; this.value=''; this.disabled=false; this.hidden=false; this.offsetParent={}; }
 append(...nodes){ nodes.forEach(n=>this.appendChild(n)); }
 appendChild(n){ this.children.push(n); n.parent=this; return n; }
 replaceChildren(...nodes){ this.children=[]; this.append(...nodes); }
 setAttribute(k,v){ this[k]=v; }
 focus(){ document.activeElement=this; }
 remove(){ if(this.parent) this.parent.children=this.parent.children.filter(x=>x!==this); }
 querySelectorAll(q){ let all=[]; const visit=x=>{ for(const c of x.children){ all.push(c); visit(c); } }; visit(this);
   if(q==='input') return all.filter(x=>x.tag==='input');
   if(q==='input:not([disabled])') return all.filter(x=>x.tag==='input'&&!x.disabled);
   return all.filter(x=>['button','input'].includes(x.tag)&&!x.disabled&&!x.hidden);
 }
 get textContent(){return (this._text||'')+this.children.map(x=>x.textContent).join('');} set textContent(v){this._text=String(v);this.children=[];}
}
const document={body:new El('body'),createElement:t=>new El(t),activeElement:null};
function gcEl(tag,cls,text){const x=document.createElement(tag);if(cls)x.className=cls;if(text!==undefined)x.textContent=text;return x;}
let lang='en'; const t=()=>T[lang], pausePolling=()=>{}, resumePolling=()=>{};
let request; const postJSON=async (path,body)=>{request={path,body};return {ok:true};};
const runAction=async (button, fn, done)=>{const r=await fn();if(r.ok)done();};
""" + table + '\n' + groups + r"""
const trigger=new El('button'); document.body.appendChild(trigger);
const p={project_dir:'/test',recent_skills:['alpha'],add_candidates:[
 {kind:'skill',name:'alpha',description:'first and a searchable ending',origin:'personal',source:null,groups:[]},
 {kind:'skill',name:'beta',description:'second',origin:'project',source:null,groups:['Other']},
 {kind:'plugin',name:'plug@market',description:'plugin',origin:'plugin',source:null,groups:[]}]};
trigger.onclick=()=>openGroupAdd(p,{name:'Demo',members:[]},trigger);trigger.onclick();
const overlay=document.body.children[1], dialog=overlay.children[0], search=dialog.children[1], list=dialog.children[4], footer=dialog.children[6];
assert.strictEqual(dialog.role,'dialog');assert.strictEqual(dialog['aria-modal'],'true');assert.strictEqual(document.activeElement,search);
dialog.onkeydown({key:'Tab',shiftKey:true,preventDefault(){}});assert.strictEqual(document.activeElement,footer.children[2]);
let inputs=list.querySelectorAll('input'); assert.strictEqual(inputs.length,3);
const descriptions=list.children.filter(x=>x.tag==='label').flatMap(row=>row.children[1].children).filter(x=>x.className==='ga-description');
assert(descriptions.some(x=>x.textContent==='first and a searchable ending' && x.title===x.textContent));
search.value='searchable ending'; search.oninput(); assert.deepStrictEqual(list.querySelectorAll('input').map(x=>x.dataset.key), ['skill:alpha']);
search.value=''; search.oninput(); inputs=list.querySelectorAll('input');
inputs.find(x=>x.dataset.key==='skill:alpha').onchange();
search.value='beta'; search.oninput(); assert.strictEqual(dialog.children[3].hidden,false);
dialog.children[3].onclick(); assert.strictEqual(list.querySelectorAll('input').length,1);
footer.children[1].children[1].onclick();
(async()=>{await footer.children[3].onclick();assert.strictEqual(request.path,'/api/group');assert.strictEqual(request.body.mode,'manual');
 assert.deepStrictEqual(request.body.members,[{kind:'skill',name:'alpha',source:null}]);assert.strictEqual(document.activeElement,trigger);
 trigger.onclick();const d=document.body.children[1].children[0];d.onkeydown({key:'Escape',preventDefault(){}});assert.strictEqual(document.activeElement,trigger);
})().catch(e=>{console.error(e);process.exit(1)});
"""
    result = subprocess.run([shutil.which('node'), '-'], input=script, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    css = re.search(r'\.ga-description\s*\{([^}]+)\}', hud.PAGE).group(1)
    assert 'text-overflow:ellipsis' in css and 'white-space:nowrap' in css and 'overflow:hidden' in css


def check_type_scale():
    """글자 크기는 11/12/13/15/20px 다섯 단계만 쓴다(#50). <style> 안의 font-size와 font 약식을 본다."""
    css = re.search(r"<style>(.*?)</style>", hud.PAGE, re.S).group(1)
    sizes = set(re.findall(r"font-size:\s*([^;}]+)", css)) | set(re.findall(r"[^-]font:\s*(?:\w+\s+)*?(\d[\d.]*px)", css))
    bad = sorted(s.strip() for s in sizes if s.strip() not in {"11px", "12px", "13px", "15px", "20px"})
    assert not bad, f"다섯 단계 밖의 글자 크기: {bad}"


def main():
    node = shutil.which("node")
    if not node:
        print("SKIP (node 없음)")
        return
    blocks = re.findall(r"<script>(.*?)</script>", hud.PAGE, re.S)
    assert blocks, "PAGE에 <script>가 없다"
    for i, js in enumerate(blocks):
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
            f.write(js)
            path = f.name
        try:
            r = subprocess.run([node, "--check", path], capture_output=True, text=True)
            assert r.returncode == 0, f"script[{i}] 문법 오류:\n{r.stderr}"
        finally:
            os.unlink(path)
    check_worktrees(max(blocks, key=len))
    check_tokens(max(blocks, key=len))
    check_skill_switch(max(blocks, key=len))
    check_fixed_skill(max(blocks, key=len))
    check_skills_table(max(blocks, key=len))
    check_instructions_table(max(blocks, key=len))
    check_post_json(max(blocks, key=len))
    check_agy_approval_dialog(max(blocks, key=len))
    check_agy_plugin_editor(max(blocks, key=len))
    check_first_confirmation_preview(max(blocks, key=len))
    check_summary_languages(max(blocks, key=len))
    check_instruction_sync(max(blocks, key=len))
    check_group_follow_up(max(blocks, key=len))
    check_groups_cards(max(blocks, key=len))
    check_group_add_dialog(max(blocks, key=len))
    check_first_group_picker(max(blocks, key=len))
    check_overview(max(blocks, key=len))
    check_headline_grouping(max(blocks, key=len))
    check_onboarding(max(blocks, key=len))
    check_onboarding_save(max(blocks, key=len))
    check_sidebar_labels(max(blocks, key=len))
    check_periodic_tick(max(blocks, key=len))
    check_run_action(max(blocks, key=len))
    check_content_pause(max(blocks, key=len))
    check_action_timeout(max(blocks, key=len))
    check_tab_click(max(blocks, key=len))
    check_project_preview(max(blocks, key=len))
    check_worktree_board(max(blocks, key=len))
    check_type_scale()
    # 그룹 해제는 설정을 되돌린다(#29). 확인창이 예전 동작을 말하면 안 된다.
    assert "Only the skill links are removed" not in hud.PAGE and "연결한 스킬만 지웁니다" not in hud.PAGE
    print(f"PASS ({len(blocks)} script block)")


if __name__ == "__main__":
    main()
