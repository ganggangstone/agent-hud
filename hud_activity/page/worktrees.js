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
// 하위 에이전트는 도는 것만 줄로 보이고, 끝난 것(세션이 끝나 끝 시각이 없는 것 포함)은 보이는 범위에 걸쳤어도 세션마다
// 「끝난 하위 에이전트 N개」 한 줄로 접는다(목록·도식 같다). 도식은 접힌 동안 그 실행 구간을 부모 줄 위 상자(wtbSubBoxes)로 그린다.
function wtbSubRows(s){
  const all = s.subagent_list || [], live = sub => sub.end == null && !wtbEnded(s);
  const hidden = all.filter(sub => !live(sub)), open = wtbSubOpen.has(wtbKey(s));
  return {subs: hidden.length && open ? all : all.filter(live), folded: hidden.length, open, hidden};
}
// 접힌 끝난 하위 에이전트의 실행 구간 중 보이는 범위에 걸친 것. 끝 시각이 없으면 세션이 끝난 시각(at)까지 돈 것으로 본다.
function wtbSubBoxes(s, from, now){
  const {open, hidden} = wtbSubRows(s);
  return open ? [] : hidden.map(sub => ({sub, start: sub.start, end: sub.end ?? s.at})).filter(b => b.end >= from && b.start <= now);
}
const wtbSubToggle = s => { const k = wtbKey(s); if(!wtbSubOpen.delete(k)) wtbSubOpen.add(k); };
// 상태점은 색과 함께 모양으로도 가른다: 승인 대기 ▲(a) · 작업 중 ●(w) · 대기 ○(i) · 소식 없음 점선 ○(u) · 종료 ■(e).
// 목록(wtb-sd)·도식(wtbSvgDot)·범례(wtbLegend)가 이 값 하나를 쓴다.
const wtbDot = s => s.state === 'approval_requested' ? 'a' : ACTIVITY_WORKING.includes(s.state) ? 'w' : wtbQuiet(s) ? 'u' : wtbEnded(s) ? 'e' : 'i';
function wtbSvgDot(parent, cx, cy, code){
  const cls = 'dot ' + code;
  return code === 'a' ? svgEl(parent, 'path', {d: `M${cx} ${cy - 5}l5 9h-10z`, class: cls})
    : code === 'e' ? svgEl(parent, 'rect', {x: cx - 4, y: cy - 4, width: 8, height: 8, rx: 1, class: cls})
    : svgEl(parent, 'circle', {cx, cy, r: 4.5, class: cls});
}
function wtbLegend(){
  const el = gcEl('div', 'wtb-legend');
  for(const [code, label] of [['a', t().wtb_st_approval], ['w', t().ov_st_work], ['i', t().ov_st_idle], ['u', t().wtb_quiet], ['e', t().wtb_st_ended]]){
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
  // 「선언 전」은 도식 막대 글자로 쓰지 않는다(점선과 툴팁으로 충분하다). 선언이 하나도 없으면 상태 글자(idle)를 쓴다.
  if(!stages.length || first - start >= 1) add('none', stages.length ? '' : idle, start, first);
  for(const st of stages) add(st.end == null && live ? 'cur' : 'done', st.stage, st.start, st.end ?? end, st.task, st.end == null && live ? st.progress : null);
  return bars;
}
// 세션 막대. 승인을 기다리는 동안은 마지막 관측부터 지금까지 빗금(wait)으로 잇는다.
function wtbSessionBars(s, from, now){
  const waiting = s.state === 'approval_requested', live = !wtbEnded(s);
  // 단계를 선언하지 않은 세션의 막대 글자는 상태다. 승인 대기는 막대에 짧게 쓰고 경과(「승인 대기 · N분째」)는 툴팁에만 둔다.
  const bars = wtbBars(s.stages || [], s.start ?? s.at, live && !waiting ? now : s.at, live, from,
                       wtbQuiet(s) ? t().wtb_chip_none : waiting ? t().wtb_st_approval : wtbStateWord(s));
  if(waiting && !(s.stages || []).length) for(const b of bars) b.tip = wtbStateWord(s);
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
function renderWorktreeBoard(c, p, worktrees){
  c.className = 'wtb-page';
  const groupResults = (worktrees?.rows || []).filter(row => row.result?.kind === 'group');
  if(groupResults.length){
    const box = gcEl('section', 'wtb-idle'); box.appendChild(gcEl('h2', '', t().group_auto_results));
    for(const row of groupResults){
      const line = gcEl('div', '');
      const path = gcEl('span', 'wtb-path', wtbPath(row.path)); path.title = row.path;
      const status = gcEl('span', '', row.result.ok ? t().group_auto_applied : t().group_auto_apply_failed);
      if(!row.result.ok && row.result.error) status.title = row.result.error;
      line.appendChild(path); line.appendChild(status);
      if(row.result.ok){ const detail = rememberDetails(gcEl('details', ''), 'group-result:' + row.path); detail.appendChild(gcEl('summary', '', t().ob_details)); detail.appendChild(gcEl('span', '', t().group_auto_approval)); line.appendChild(detail); }
      box.appendChild(line);
    }
    c.appendChild(box);
  }
  if(!p.registered || p.unavailable){ c.appendChild(gcEl('div', 'empty', p.unavailable ? t().activity_unavailable : t().activity_project)); return; }
  const now = Date.now() / 1000, sessions = p.sessions || [];
  const redraw = wtbRedraw;
  if(!sessions.some(s => wtbKey(s) === wtbSelected)) wtbSelected = sessions.length ? wtbKey(wtbLanes(p, sessions)[0].sessions[0]) : '';
  (wtbView === 'diagram' ? wtbDiagram : wtbList)(c, p, sessions, now, redraw);
  const selected = sessions.find(s => wtbKey(s) === wtbSelected);
  if(selected) c.appendChild(wtbStrip(selected, p));
}
// 세션을 고른다. at(단계 막대의 시작 시각)을 주면 다시 그린 뒤 아래 기록에서 그 시각이 든 단계 줄로
// 스크롤하고 잠깐 강조한다. 막대 시작은 단계 시작과 같고, 빗금·점선 꼬리는 그 시각이 든 단계로 간다.
// 맞는 줄이 없으면(읽은 것이 없어 기록에 「선언 전」 줄이 없는 세션의 선언 전 막대) 고르기만 한다.
function wtbPick(s, redraw, at){
  wtbSelected = wtbKey(s); redraw();
  if(at == null) return;
  const rows = [...document.querySelectorAll('.wtb-lr')], row = rows.findLast(r => +r.dataset.at <= at);
  if(!row) return;
  row.className = row.className.replace(/ flash/g, ''); void row.offsetWidth; row.className += ' flash';
  row.scrollIntoView({block: 'center', behavior: 'smooth'});
}
function wtbRedraw(){ if(lastState) paintBody(lastState); }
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
// 종료된 세션 접기 줄. 목록과 도식이 같은 wtbEndedOpen을 써서 함께 접히고 펴진다.
// 세션이 모두 종료인 워크트리 묶음은 접혀 있는 동안 통째로 숨기고 이 줄의 개수로만 센다(도식과 같다).
function wtbEndedFold(ended, redraw){
  const quiet = ended.filter(wtbQuiet).length;
  const fold = gcEl('button', 'wtb-fold', t().wtb_ended(ended.length - quiet, quiet, wtbEndedOpen));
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
        const td = gcEl('td', 'wtb-wt'); td.rowSpan = lane.sessions.reduce((n, x) => { const r = wtbSubRows(x); return n + 1 + r.subs.length + (r.folded ? 1 : 0); }, 0);
        // '/' 뒤에서 줄을 바꿀 수 있게 <wbr>을 넣는다. 보이지 않는 문자는 복사한 글에 섞이므로 쓰지 않는다.
        const br = td.appendChild(gcEl('div', 'wtb-br'));
        lane.branch.split('/').forEach((part, i, all) => { const last = i === all.length - 1; br.appendChild(document.createTextNode(last ? part : part + '/')); if(!last) br.appendChild(document.createElement('wbr')); });
        const path = gcEl('div', 'wtb-path', wtbPath(lane.path)); path.title = lane.path; td.appendChild(path);
        tr.appendChild(td);
      }
      const who = gcEl('td', '');
      who.appendChild(gcEl('div', 'wtb-task' + (s.task ? '' : ' no'), s.task || t().wtb_no_task));
      const agent = gcEl('div', 'wtb-ag');
      agent.appendChild(gcEl('i', 'wtb-sd ' + wtbDot(s)));
      agent.appendChild(gcEl('b', '', p.providers[s.provider] || s.provider));
      agent.appendChild(gcEl('span', '', wtbStateWord(s) + (s.branch && s.branch !== lane.branch ? ' · ' + s.branch : '')));
      if(wtbQuiet(s)) agent.title = t().wtb_unknown_tip;
      who.appendChild(agent); tr.appendChild(who);
      const stage = gcEl('td', '');
      stage.appendChild((s.stages || []).length ? wtbTrail(s.stages, !wtbEnded(s), now) : gcEl('span', 'wtb-nosig', t().wtb_chip_none));
      tr.appendChild(stage);
      tbody.appendChild(tr);
      // 하위 에이전트는 세션 아래 줄로 들여 쓴다. 누르면 그 세션을 고른다.
      const subRows = wtbSubRows(s);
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
    ...wtbSessionBars(s, from, now), ...wtbSubRows(s).subs.flatMap(sub => wtbSubBars(sub, s, from, now)), ...wtbSubBoxes(s, from, now)]))
    .filter(b => b.kind !== 'unk').map(b => [b.start, b.end]);
  const gaps = wtbGaps(spans, from, now, X1 - X0), x = wtbScale(from, now, X0, X1, wtbGapsOpen ? [] : gaps);
  const head = gcEl('div', 'wtb-head');
  head.appendChild(gcEl('h1', '', t().wtb_diagram_title));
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
      const {subs, folded, open} = wtbSubRows(s), h = 34 + 24 * (subs.length + (folded ? 1 : 0));
      const g = svgEl(svg, 'g', {class: 'row', 'data-session': wtbKey(s)});
      const pick = at => wtbPick(s, redraw, at);
      g.onclick = () => pick();
      svgEl(g, 'rect', {x: 12, y, width: W - 24, height: h, class: wtbKey(s) === wtbSelected ? 'sel' : 'hit'});
      const dot = wtbSvgDot(g, 30, y + 13, wtbDot(s));
      if(wtbQuiet(s) || s.state === 'approval_requested') svgEl(dot, 'title', {}, wtbQuiet(s) ? t().wtb_unknown_tip : wtbStateWord(s));
      const task = svgEl(g, 'text', {x: 42, y: y + 17, class: 'task' + (s.task ? '' : ' no')}, wtbFit(s.task || t().wtb_no_task, X0 - 54, 13));
      svgEl(task, 'title', {}, s.task || t().wtb_no_task);
      svgEl(g, 'text', {x: 42, y: y + 31, class: 'pt'}, p.providers[s.provider] || s.provider);
      const room = (bars, i) => i + 1 < bars.length ? x(bars[i + 1].start) : X1;
      // 접힌 끝난 하위 에이전트는 부모 줄 위 반투명 상자로 단계 막대보다 먼저(뒤에) 그린다. 누르면 펼친다.
      for(const box of wtbSubBoxes(s, from, now)){
        // 최소 폭 4px 가 오른쪽 경계(X1)를 넘으면 시작점을 왼쪽으로 옮겨 상자를 [X0, X1] 안에 둔다.
        const width = Math.max(4, x(box.end) - x(box.start)), left = Math.min(x(box.start), X1 - width);
        const r = svgEl(g, 'rect', {x: left, y: y + 2, width, height: 30, class: 'subbox'});
        svgEl(r, 'title', {}, `↳ ${box.sub.task || box.sub.type || t().wtb_sub} · ${wtbHM(box.start)}–${wtbHM(box.end)} · ${wtbLen(box.end - box.start)}`);
        r.onclick = e => { e.stopPropagation(); wtbSubToggle(s); redraw(); };
      }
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
