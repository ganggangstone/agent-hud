let lastLoad = null;
const detailOpen = new Set();
function rememberDetails(details, key){
  details.open = detailOpen.has(key);
  details.ontoggle = () => { if(details.open) detailOpen.add(key); else detailOpen.delete(key); };
  return details;
}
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
  const groups = new Map();
  for(const [name, value] of rows){
    const key = JSON.stringify([value.tokens, !!value.truncated]);
    if(!groups.has(key)) groups.set(key, {names: [], value});
    groups.get(key).names.push(shortAgent(name));
  }
  el.innerHTML = title + [...groups.values()].map(({names, value: v}) =>
    `<div class="r"><span>${names.join(', ')}${v.truncated ? ' <span class="f">' + t().hl_truncated + '</span>' : ''}</span><b class="${v.tokens === null ? 'dim' : ''}">${v.tokens === null ? t().hl_tok_na : t().hl_tok(v.tokens)}</b></div>`).join('')
    + `<div class="r f"><span>${t().hl_instr(first.instructions)} · ${t().hl_skills(first.skills)}</span><button type="button" id="sbSumMore">${t().sb_sum_more}</button></div>`;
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
    line.textContent = t().skills_count(tk.skills) + (tk.state === 'setup' ? '' : ' · ' + (t().tok_hint[tk.state] || t().tok_hint.error));
    const details = document.createElement('details');
    rememberDetails(details, 'token-setup');
    const summary = document.createElement('summary'); summary.textContent = t().tok_setup_details;
    const cmd = document.createElement('code'); cmd.textContent = tk.setup; cmd.style.userSelect = 'all';
    const copy = document.createElement('button'); copy.className = 'gc-b'; copy.type = 'button'; copy.textContent = t().tok_copy;
    copy.onclick = async () => { try { await navigator.clipboard.writeText(tk.setup); copy.textContent = t().tok_copied; } catch(e) { window.prompt(t().tok_copy, tk.setup); } };
    details.appendChild(summary); details.appendChild(cmd); details.appendChild(copy); box.appendChild(details);
  }
  c.appendChild(box);
}
const fmtTime = ts => new Date(ts*1000).toLocaleDateString(undefined,{month:'2-digit',day:'2-digit'}) + ' ' + new Date(ts*1000).toLocaleTimeString(undefined,{hour:'2-digit',minute:'2-digit'});
const TITLE_MAP = { Activity: 'title_activity', Groups: 'title_groups', 'Instructions & agents (read-only)': 'title_instructions', 'Skills (who can see them)': 'title_skills', Worktrees: 'title_worktrees', Settings: 'ob_settings' };
const TABS = ['Activity', 'Skills (who can see them)', 'Instructions & agents (read-only)', 'Groups', 'Worktrees', 'Settings'];
// ?tab= 이 있으면 그걸 쓴다. 특정 탭을 링크로 걸거나 캡처할 때 필요하다.
let activeTab = new URLSearchParams(location.search).get('tab') || localStorage.getItem('agent-hud-tab') || TABS[0];
if(activeTab === 'Overview') activeTab = 'Activity';
// 탭 이름이 바뀌면 저장된 값이 어느 패널과도 안 맞아 빈 화면이 된다.
if(!TABS.includes(activeTab)) activeTab = TABS[0];
function selectTab(tab){
  if(tab !== activeTab) clearPreviewPauses();
  activeTab = tab;
  renderOnboarding(lastState && lastStateUrl === stateUrl() ? lastState.onboarding : null);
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
const pollingPauses = new Set();
function pausePolling(reason){ pollingPauses.add(reason); }
function resumePolling(reason){ pollingPauses.delete(reason); }
function clearPreviewPauses(){
  for(const reason of pollingPauses){
    if(reason?.nodeType){ reason._contentRequest = (reason._contentRequest || 0) + 1; reason.classList?.remove('open'); resumePolling(reason); }
  }
}
function prunePollingPauses(){
  for(const reason of pollingPauses) if(reason?.nodeType && reason.isConnected === false) resumePolling(reason);
}
function rerender(){ const app = document.getElementById('app'); if(app) app.dataset.activity = ''; return tick(); }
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
async function fetchTimed(path, options, read){
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 60000);
  try { return await read(await fetch(path, {...options, signal: controller.signal})); }
  finally { clearTimeout(timeout); }
}
async function postJSON(path, body){
  return fetchTimed(path, {method: 'POST', body: JSON.stringify(body)}, response => {
    if(!response.ok) throw new Error('HTTP ' + response.status);
    return response.json();
  });
}
function showActionError(anchor, error){
  const notice = document.createElement('div'); notice.className = 'gc-miss';
  notice.setAttribute('role', 'alert'); notice.textContent = t().action_failed; notice.title = String(error);
  if(anchor?.after){ anchor.after(notice); anchor._actionError = notice; } else document.getElementById('app').prepend(notice);
}
async function runAction(button, fn, onSuccess, options = {}){
  const anchor = button || document.activeElement?.closest?.('button, select, input') || null;
  const pause = Symbol('action'); pausePolling(pause);
  const wasDisabled = !!anchor?.disabled;
  if(anchor){ anchor._actionError?.remove(); anchor._actionError = null; anchor.disabled = true; anchor.classList?.add('busy'); }
  let succeeded = false;
  try {
    const result = await fn();
    if(!result?.ok){ if(result && options.onFailure) options.onFailure(result); throw new Error(result?.error || t().error); }
    if(onSuccess) onSuccess(result);
    succeeded = true;
    return true;
  } catch(error){
    showActionError(anchor, error);
    return false;
  } finally {
    if(anchor){ anchor.disabled = options.keepDisabled ? true : wasDisabled; anchor.classList?.remove('busy'); }
    resumePolling(pause);
    if(succeeded && options.refresh !== false) await tick();
  }
}
async function forgetProject(path, button){
  if(!confirm(t().forget_confirm(path))) return;
  return runAction(button, () => postJSON('/api/unregister', {path}), () => {
    favorites = favorites.filter(p => p !== path); saveFavorites();
    delete recents[path]; localStorage.setItem('agent-hud-recents', JSON.stringify(recents));
    if(selectedProject === path){
      selectedProject = ''; localStorage.removeItem('agent-hud-project');
      clearPreviousOverview();
    }
  });
}
function clearPreviousOverview(){
  renderOnboarding(null);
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
  if(selectedProject !== path){ clearPreviewPauses(); clearPreviousOverview(); }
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
let sidebarOpen = readJSON('agent-hud-sidebar-open', {}), sidebarLastActive = null;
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
  const repos = p?.project_repos || {};
  const byRoot = new Map();
  for(const path of list){
    let root = path; const visited = new Set();
    while(repos[root] && repos[root] !== root && !visited.has(root)){ visited.add(root); root = repos[root]; }
    if(!byRoot.has(root)) byRoot.set(root, []);
    byRoot.get(root).push(path);
  }
  const groups = [...byRoot].map(([root, members]) => ({root, members,
    selected: members.includes(root) ? root : [...members].sort((a,b) => (recents[b] || 0) - (recents[a] || 0))[0],
    pinned: favorites.includes(root) || members.some(path => favorites.includes(path)),
    recent: Math.max(recents[root] || 0, ...members.map(path => recents[path] || 0))}));
  const active = p?.project_dir;
  if(active !== sidebarLastActive){
    sidebarLastActive = active;
    const activeGroup = groups.find(g => g.members.includes(active));
    if(activeGroup && active !== activeGroup.root && activeGroup.members.length > 1){
      sidebarOpen[activeGroup.root] = true;
      localStorage.setItem('agent-hud-sidebar-open', JSON.stringify(sidebarOpen));
    }
  }
  const counts = new Map();
  for(const path of new Set([...groups.map(g => g.root), ...list])) counts.set(baseName(path), (counts.get(baseName(path)) || 0) + 1);
  const matches = path => path.toLowerCase().includes(q);
  const visible = g => !q || matches(g.root) || g.members.some(matches);
  const forgetGroup = async (g, button) => {
    if(g.members.length === 1){ await forgetProject(g.members[0], button); return; }
    if(!confirm(t().sidebar_forget_group(g.members.length))) return;
    const removed = [];
    const ok = await runAction(button, async () => {
      for(const path of g.members){
        const result = await postJSON('/api/unregister', {path});
        if(!result.ok) throw new Error(result.error || t().error);
        removed.push(path);
      }
      return {ok:true};
    }, null, {refresh:false});
    const remaining = g.members.some(path => !removed.includes(path));
    favorites = favorites.filter(path => path === g.root ? remaining : !removed.includes(path)); saveFavorites();
    for(const path of removed) delete recents[path];
    localStorage.setItem('agent-hud-recents', JSON.stringify(recents));
    if(removed.includes(selectedProject)){ selectedProject = ''; localStorage.removeItem('agent-hud-project'); clearPreviousOverview(); }
    if(ok) await tick();
  };
  function entry(g, path, child){
    const it = document.createElement('div');
    const open = !!sidebarOpen[g.root] || !!q;
    const selected = child || g.members.length === 1 ? path === active : g.root === active || (!open && g.members.includes(active));
    it.className = 'sb-item' + (child ? ' sb-child' : '') + (selected ? ' active' : '') + (!child && g.pinned ? ' pinned' : '');
    if(selected) it.setAttribute('aria-current', 'location');
    it.title = child || g.members.length === 1 ? path : g.root;
    if(!child && g.members.length > 1){
      const toggle = document.createElement('button'); toggle.type = 'button'; toggle.className = 'sb-fold';
      toggle.textContent = open ? '▾' : '▸'; toggle.setAttribute('aria-expanded', String(open));
      toggle.setAttribute('aria-label', open ? t().sidebar_collapse : t().sidebar_expand);
      toggle.onclick = e => { e.stopPropagation(); sidebarOpen[g.root] = !open; localStorage.setItem('agent-hud-sidebar-open', JSON.stringify(sidebarOpen)); renderSidebarList(); };
      it.appendChild(toggle);
    } else {
      const dot = document.createElement('span'); dot.className = 'sb-dot' + (selected ? '' : ' idle'); it.appendChild(dot);
    }
    const name = document.createElement('span'); name.className = 'sb-name';
    const labelPath = child || g.members.length === 1 ? path : g.root;
    const duplicate = counts.get(baseName(labelPath)) > 1 && parentName(labelPath);
    if(!child && duplicate){
      const primary = document.createElement('span'); primary.className = 'sb-repo-name'; primary.textContent = baseName(labelPath);
      const parent = document.createElement('span'); parent.className = 'sb-repo-parent'; parent.textContent = parentName(labelPath);
      name.appendChild(primary); name.appendChild(parent);
    } else {
      const label = duplicate ? parentName(labelPath) + ' / ' + baseName(labelPath) : baseName(labelPath);
      const characters = Array.from(label), middle = Math.ceil(characters.length / 2);
      const start = document.createElement('span'); start.className = 'sb-name-start'; start.textContent = characters.slice(0, middle).join('');
      const end = document.createElement('span'); end.className = 'sb-name-end';
      const endText = document.createElement('span'); endText.className = 'sb-name-end-text'; endText.textContent = characters.slice(middle).join('');
      end.appendChild(endText); name.appendChild(start); name.appendChild(end);
    }
    it.appendChild(name);
    const groupName = p.project_groups && p.project_groups[path];
    if(groupName){ const grp = document.createElement('span'); grp.className = 'sb-grp'; grp.textContent = groupName; it.appendChild(grp); }
    if(!child){
      const pin = document.createElement('button'); pin.className = 'sb-pin'; pin.title = g.pinned ? t().unpin_tip : t().pin_tip;
      pin.innerHTML = g.pinned
        ? '<svg width="13" height="13" viewBox="0 0 24 24" fill="currentColor"><path d="M12 2l2.6 6.6L21 9.3l-5 4.6L17.3 21 12 17.6 6.7 21 8 13.9l-5-4.6 6.4-.7L12 2z"/></svg>'
        : '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 2l2.6 6.6L21 9.3l-5 4.6L17.3 21 12 17.6 6.7 21 8 13.9l-5-4.6 6.4-.7L12 2z"/></svg>';
      pin.onclick = e => { e.stopPropagation(); favorites = g.pinned ? favorites.filter(x => x !== g.root && !g.members.includes(x)) : [...favorites, g.root]; saveFavorites(); renderSidebarList(); };
      it.appendChild(pin);
    }
    const rm = document.createElement('button'); rm.className = 'sb-pin sb-rm'; rm.title = t().forget_tip; rm.textContent = '×';
    rm.onclick = e => { e.stopPropagation(); return child ? forgetProject(path, rm) : forgetGroup(g, rm); }; it.appendChild(rm);
    it.onclick = () => chooseProject(child ? path : g.selected);
    return it;
  }
  function group(labelKey, items){
    const shown = items.filter(visible); if(!shown.length) return;
    const section = document.createElement('div'); section.className = 'sb-group';
    const label = document.createElement('div'); label.className = 'sb-label'; label.textContent = t()[labelKey];
    if(labelKey === 'sidebar_all'){ const n = document.createElement('span'); n.className = 'sb-count'; n.textContent = ' ' + groups.length; label.appendChild(n); }
    section.appendChild(label);
    for(const g of shown){
      section.appendChild(entry(g, g.selected, false));
      if(g.members.length > 1 && (sidebarOpen[g.root] || q)){
        for(const path of g.members){
          if(path === g.root || (q && !matches(g.root) && !matches(path))) continue;
          section.appendChild(entry(g, path, true));
        }
      }
    }
    listWrap.appendChild(section);
  }
  const pinned = groups.filter(g => g.pinned);
  const recent = groups.filter(g => !g.pinned && g.recent).sort((a,b) => b.recent - a.recent).slice(0, 5);
  const rest = groups.filter(g => !g.pinned && !recent.includes(g));
  group('sidebar_favorites', pinned); group('sidebar_recent', recent); group('sidebar_all', rest);
  if(!list.length || (q && !groups.some(visible))){
    const empty = document.createElement('div'); empty.className = 'sb-empty'; empty.textContent = !list.length ? t().no_project_yet : t().sidebar_no_match; listWrap.appendChild(empty);
  }

  const add = document.createElement('div'); add.className = 'sb-add'; add.textContent = t().add_project;
  add.title = t().add_project_tip;
  add.onclick = async () => {
    const pause = Symbol('project-picker'); pausePolling(pause);
    let changed = false;
    try{
      let path = '';
      try{
        const p = await postJSON('/api/pick-folder');
        path = p.ok ? p.path : (prompt(t().add_project_prompt) || '').trim();
      } catch(e){ path = (prompt(t().add_project_prompt) || '').trim(); }
      if(path) changed = await runAction(add, () => postJSON('/api/register', {path}), () => chooseProject(path));
    } finally { resumePolling(pause); if(changed) await tick(); }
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
  if(open){ box._contentRequest = (box._contentRequest || 0) + 1; box.classList.remove('open'); resumePolling(box); if(caretEl) caretEl.textContent = '▸ '; return; }
  const request = box._contentRequest = (box._contentRequest || 0) + 1;
  pausePolling(box);
  if(caretEl) caretEl.textContent = '▾ ';
  let success = false;
  try {
    if(!contentCache[path]){
      box.classList.add('open'); box.textContent = t().loading;
      const d = await fetchTimed('/api/content?path=' + encodeURIComponent(path), {}, async r => {
        const value = await r.json();
        if(!r.ok || !value.ok) throw new Error(value.error || t().error);
        return value;
      });
      contentCache[path] = d.text;
    }
    if(box._contentRequest !== request) return;
    box.textContent = contentCache[path]; box.classList.add('open'); success = true;
  } catch(e){ if(box._contentRequest === request){ box.textContent = t().error; box.title = String(e); box.classList.add('open'); } }
  finally { if(!success && box._contentRequest === request) resumePolling(box); }
}
async function toggle(name, enable, dotEl){
  return runAction(dotEl, () => postJSON('/api/toggle', {name, enable, project: currentProjectDir}));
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
  return runAction(el, () => postJSON('/api/skilltoggle', {name, value, project: currentProjectDir}));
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
async function editGroup(action, group, member, kind, source, editor, plugin){
  return runAction(null, () => postJSON('/api/group', {action, group, member, kind: kind || 'plugin', source, plugin, project: currentProjectDir}), () => {
    if(editor) editor.remove();
    else if(action === 'snapshot') selectTab('Groups');
  });
}
async function connectClaude(keep){
  return runAction(null, () => postJSON('/api/claudeconnect', {keep, project: currentProjectDir}));
}
async function setLinkDirs(dirs){
  return runAction(null, () => postJSON('/api/linkdirs', {dirs, project: currentProjectDir}));
}
async function linkSkill(names, on, el, source){
  return runAction(el, () => postJSON('/api/linkskill', {names: [].concat(names), on, project: currentProjectDir, source}));
}
function agyReason(reason){
  const suffixes = [[': excluded by user', 'agy_user_excluded'], [': disabled globally', 'agy_global_off'],
    [': same name has group and outside sources', 'agy_same_name']];
  for(const [suffix, key] of suffixes) if(reason.endsWith(suffix)) return reason.slice(0, -suffix.length) + ': ' + t()[key];
  const phrases = [['invalid JSON', 'agy_invalid_json'], ['exclude must be an array of strings', 'agy_invalid_exclude'],
    ['duplicate exclude values', 'agy_duplicate'], ['custom plugin paths require discovery', 'agy_custom_plugins'],
    ['사용자 파일이 있어 자동으로 숨기지 않습니다', 'agy_git_user'],
    ['미추적 파일을 자동으로 숨기지 않습니다', 'agy_git_visible'],
    ['공용 Git 제외는 다른 워크트리에도 적용됩니다', 'agy_git_shared'],
    ['remote plugin unverified', 'codex_remote_reason'], ['installation not confirmed', 'codex_install_reason'],
    ['multiple or missing cached versions', 'codex_versions_reason'], ['invalid user enabled value', 'codex_invalid_reason'],
    ['unverified plugin manifest', 'codex_manifest_reason'], ['invalid TOML', 'codex_invalid_toml'],
    ['Codex settings remain:', 'codex_remaining'], ['Antigravity exclusions remain:', 'agy_remaining'],
    ['For approval and release, apply this group again in HUD and approve OFF, or run agent-hud apply with an empty group and the preview fingerprint using --agy-fingerprint and --approve-agy-files for tracked files.', 'settings_release_help'],
    ['bundled skills not yet available for inspection', 'codex_bundled_reason']];
  for(const [phrase, key] of phrases) if(reason.includes(phrase)) return reason.replace(phrase, t()[key]);
  return reason;
}
function agentPreviewSummary(preview, inReview = false){
  const s = preview?.summary;
  if(!s) return '';
  const cc = s.claude, cx = s.codex, agy = s.agy;
  const change = cc.settings_change === null ? t().summary_check : cc.settings_change ? t().summary_changed : t().summary_unchanged;
  const codexChange = cx.blocked ? t().summary_blocked : cx.changed ? t().summary_codex_keys(cx.keys) : t().summary_unchanged;
  const tracked = s.tracked_files?.length ? (inReview ? t().summary_tracked_here(s.tracked_files.join(', ')) : t().summary_tracked_next(s.tracked_files.join(', '))) : '';
  if(s.stopping) return [t().summary_stop_title, t().summary_claude_stop,
    t().summary_codex_stop(codexChange), t().summary_agy_stop(agy.files.length, agy.files.join(', ') || t().summary_unchanged), tracked].filter(Boolean).join('\n');
  return [t().summary_title, cc.managed === false ? `Claude Code: ${t().group_state_unmanaged} · ${t().summary_unchanged}` : t().summary_claude(cc.skills, cc.excluded, change) + ` · ${t().group_state_auto}`,
    t().summary_codex(codexChange) + (cx.command_required ? ` · ${t().group_state_cmd}` : '') +
      (cx.protected.length ? ` · ${t().summary_protected(cx.protected.length)}` : '') +
      (cx.trust && cx.trust !== 'trusted' ? ` · ${t().codex_trust_warning}` : ''),
    t().summary_agy(agy.files.length, agy.files.join(', ') || t().summary_unchanged, agy.names.length, agy.names.join(', ') || '-') + (agy.files.length ? ` · ${t().group_state_auto}` : ''), tracked].filter(Boolean).join('\n');
}
// Show the server's read-only plan; the confirmation is bound to its fingerprint.
function agyApprovalDialog(result, scope, stopping = false){
  return new Promise(resolve => {
    const el = (tag, cls, text) => { const x = document.createElement(tag); if(cls) x.className = cls; if(text !== undefined) x.textContent = text; return x; };
    const overlay = el('div', 'agy-overlay');
    const dialog = el('div', 'agy-dialog'); dialog.setAttribute('role', 'dialog'); dialog.setAttribute('aria-modal', 'true');
    const heading = el('h2', '', stopping ? t().agy_stop_preview_title : t().agy_preview_title); dialog.appendChild(heading);
    const checks = [], approvals = {}, plans = scope === 'repo' ? Object.entries(result.previews || {}) : [[result.preview?.project || result.recovery?.project, {ok: result.ok, preview: result.preview, error: result.error, recovery: result.recovery}]];
    let eligible = 0;
    for(const [path, entry] of plans){
      const box = el('section', 'agy-checkout'); box.appendChild(el('h3', '', path || t().error));
      if(entry.skipped){ box.appendChild(el('p', '', t().group_repo_skipped(path, entry.skipped))); dialog.appendChild(box); continue; }
      let preview = entry.preview;
      if(!entry.ok && entry.recovery?.fingerprint){
        box.appendChild(el('p', 'agy-warning', entry.recovery.ownership_release ? t().agy_ownership_recovery_note : t().agy_recovery_note));
        preview = {project:path, fingerprint:entry.recovery.fingerprint, recovery:true,
          plan:{files:(entry.recovery.paths || []).map(path => ({path, recovery:true, tracked_approval_required:true}))}};
      }
      if(!preview){ box.appendChild(el('p', 'agy-warning', entry.error || t().error)); dialog.appendChild(box); continue; }
      const files = (preview.plan?.files || []).filter(file => file.blocked || file.recovery || file.approval_required);
      const summary = agentPreviewSummary(preview, true);
      if(summary) box.appendChild(el('p', 'agy-summary', summary));
      let blocked = files.some(file => file.blocked);
      if(blocked) box.appendChild(el('p', 'agy-warning', t().agy_skipped_blocked));
      if(!preview.recovery && !blocked && !files.some(file => file.approval_required)) box.appendChild(el('p', '', preview.summary?.already_applied && preview.summary.claude.settings_change === false ? t().summary_already_applied : t().agy_no_file_changes));
      for(const file of files){
        const row = el('div', 'agy-file');
        row.appendChild(el('strong', '', file.path));
        if(file.blocked){ blocked = true; row.appendChild(el('p', 'agy-warning', agyReason(file.blocked))); }
        else {
          if(!file.recovery){
            const before = file.agent === 'codex' ? (file.current || []).map(c => ({key:c.key, value:c.before})) : file.current;
            const after = file.agent === 'codex' ? (file.value || []).map(c => ({key:c.key, value:c.after})) : file.value;
            row.appendChild(el('p', '', `${file.agent === 'codex' ? t().codex_settings_change : t().agy_exclude_key}: ${JSON.stringify(before)} → ${JSON.stringify(after)}`));
          }
          if(file.diff?.length){
            const details = el('details', 'agy-diff');
            details.appendChild(el('summary', '', t().agy_diff_title));
            const fmt = value => !value ? t().agy_file_absent : `${value.line_endings === 'none' ? t().agy_no_line_breaks : value.line_endings === 'mixed' ? t().agy_mixed_line_breaks : value.line_endings} · ${value.final_newline ? t().agy_final_newline : t().agy_no_final_newline}`;
            if(file.diff_format) details.appendChild(el('p', '', `${t().agy_format_label}: ${fmt(file.diff_format.before)} → ${fmt(file.diff_format.after)}`));
            const pre = el('pre', 'agy-diff-lines');
            for(const line of file.diff){
              const cls = line.startsWith('+') && !line.startsWith('+++') ? 'agy-diff-add' : line.startsWith('-') && !line.startsWith('---') ? 'agy-diff-remove' : '';
              pre.appendChild(el('span', cls, line));
            }
            details.appendChild(pre); row.appendChild(details);
          }
          if(file.created) row.appendChild(el('p', '', t().agy_new_file));
          if(file.git_exclude_note) row.appendChild(el('p', '', agyReason(file.git_exclude_note)));
          if(preview.affected_worktrees?.[file.path]?.length) row.appendChild(el('p', '', `${t().agy_worktrees}: ${preview.affected_worktrees[file.path].join(', ')}`));
          for(const reason of file.reasons || []) row.appendChild(el('p', 'agy-warning', agyReason(reason)));
          if(file.tracked_approval_required){
            if(!file.recovery) row.appendChild(el('p', 'agy-warning', t().agy_tracked_warning));
            const label = el('label', 'agy-approval'); const cb = el('input'); cb.type = 'checkbox';
            label.append(cb, document.createTextNode(' ' + (file.recovery ? t().agy_recovery_approve : t().agy_tracked_approve))); row.appendChild(label);
            checks.push({cb, path, file: file.path});
          }
        }
        box.appendChild(row);
      }
      for(const file of preview.plan?.files || []) if(!files.includes(file)){
        for(const reason of file.reasons || []) box.appendChild(el('p', 'agy-warning', `${file.path}: ${agyReason(reason)}`));
      }
      for(const conflict of preview.conflicts || []) box.appendChild(el('p', 'agy-warning', `${conflict.name}: ${t().agy_same_name} · ${[...new Set([conflict.selected, ...(conflict.sources || [])].filter(Boolean))].join(', ')}`));
      for(const warning of preview.agy_plugins?.warnings || []) box.appendChild(el('p', 'agy-warning', agyReason(warning)));
      for(const item of preview.agy_plugins?.candidates || []) if(item.disabled) box.appendChild(el('p', 'agy-warning', `${item.name}: ${t().agy_global_off}`));
      if(preview.codex?.trust && preview.codex.trust !== 'trusted') box.appendChild(el('p', 'agy-warning', t().codex_trust_warning));
      for(const path of preview.codex?.ancestor_configs || []) box.appendChild(el('p', 'agy-warning', `${path} · ${t().codex_ancestor_warning}`));
      const selectedCodex = new Set(preview.codex?.selection || []);
      const enabledCodex = new Set(preview.codex?.approved_enable || []);
      for(const item of preview.codex?.inventory?.candidates || []){
        if(item.user_enabled !== false || item.reason || !selectedCodex.has(item.id)) continue;
        if(item.project_enabled === true && !(preview.codex?.protected || []).includes(item.id) && !enabledCodex.has(item.id)) continue;
        const label = el('label', 'agy-approval'), cb = el('input'); cb.type = 'checkbox'; cb.checked = enabledCodex.has(item.id);
        label.append(cb, document.createTextNode(` ${item.id}: ${t().codex_enable_choice}`));
        cb.onchange = () => {
          if(cb.checked) enabledCodex.add(item.id); else enabledCodex.delete(item.id);
          overlay.remove(); resolve({repreview:{project:path, enabled:[...enabledCodex].sort()}});
        };
        box.appendChild(label);
      }
      for(const warning of preview.codex?.warnings || []) box.appendChild(el('p', 'agy-warning', agyReason(warning)));
      approvals[path] = {project: path, fingerprint: preview.fingerprint, files: []};
      if(enabledCodex.size) approvals[path].codex_enable = [...enabledCodex].sort();
      eligible++;
      dialog.appendChild(box);
    }
    dialog.appendChild(el('p', '', stopping ? t().agy_stop_scope_help : t().agy_scope_help));
    dialog.appendChild(el('p', '', t().agy_restore_help));
    dialog.appendChild(el('p', '', plans.some(([, entry]) => !entry.ok && entry.recovery) ? t().agy_final_recovery : t().agy_final_step));
    const actions = el('div', 'agy-actions'), cancel = el('button', 'gc-b', t().agy_cancel), apply = el('button', 'gc-b p', stopping ? t().set_clear : t().set_apply);
    cancel.type = apply.type = 'button';
    const update = () => { apply.disabled = !eligible || checks.some(x => approvals[x.path] && !x.cb.checked); };
    for(const check of checks) check.cb.onchange = update;
    cancel.onclick = () => { overlay.remove(); resolve(null); };
    apply.onclick = () => {
      if(apply.disabled) return;
      for(const check of checks) if(check.cb.checked && approvals[check.path]) approvals[check.path].files.push(check.file);
      overlay.remove(); resolve(scope === 'repo' ? {agy_approvals: approvals} : {agy_approval: approvals[plans[0][0]]});
    };
    actions.append(cancel, apply); dialog.appendChild(actions); overlay.appendChild(dialog); document.body.appendChild(overlay); update(); cancel.focus();
  });
}
async function assignSet(name, btn, scope, fromGroup, confirmation){
  const pause = Symbol('action'); pausePolling(pause); const beforeLabel = btn.textContent;
  btn._actionError?.remove(); btn._actionError = null; btn.disabled = true; btn.classList.add('busy'); btn.textContent = t().agy_loading;
  let changed = false;
  const project = currentProjectDir;
  try{
    const codexEnables = {}; let approved;
    while(true){
      btn.textContent = t().agy_loading;
      const preview = await postJSON('/api/agy-preview', {group: name, project, scope: scope || 'project', from_group: fromGroup, codex_enables:codexEnables});
      if(!preview.ok && scope !== 'repo' && !preview.recovery){ showActionError(btn, preview.error || t().error); return; }
      if(confirmation){
        const summaries = scope === 'repo' ? Object.entries(preview.previews || {}).filter(([, entry]) => entry.preview).map(([path, entry]) => `${path}\n${agentPreviewSummary(entry.preview)}`) : [agentPreviewSummary(preview.preview)];
        if(!confirm(confirmation + '\n\n' + summaries.filter(Boolean).join('\n\n'))) return;
        confirmation = null;
      }
      approved = await agyApprovalDialog(preview, scope, !name);
      if(!approved) return;
      if(!approved.repreview) break;
      codexEnables[approved.repreview.project] = approved.repreview.enabled;
    }
    const d = await postJSON('/api/activate', {group: name, project, scope, from_group: fromGroup, ...approved});
    if(scope === 'repo'){
      const rows = Object.entries(d.results || {});
      const failed = rows.filter(([, result]) => !result.ok);
      const skipped = rows.filter(([, result]) => result.skipped);
      const warnings = rows.filter(([, result]) => result.ok && result.error);
      if(d.ok) alert([t().group_repo_done(rows.length - skipped.length), ...skipped.map(([path, result]) => t().group_repo_skipped(path, result.skipped)), ...warnings.map(([path, result]) => `${path} — ${agyReason(result.error)}`)].join('\n'));
      else { showActionError(btn, [d.error, ...failed.map(([path, result]) => `${path} — ${result.error}`)].filter(Boolean).join('\n') || t().error); return; }
    } else if(!d.ok){ showActionError(btn, d.error || t().error); return; }
    else if(d.error) alert(agyReason(d.error));
    changed = true;
  } catch(e){ showActionError(btn, e); }
  finally { resumePolling(pause); btn.disabled = false; btn.textContent = beforeLabel; btn.classList.remove('busy'); if(changed) await tick(); }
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
        try{ if(await fetchTimed('/manifest.json', {}, r => r.ok)) break; } catch(e){}
        await new Promise(r => setTimeout(r, 1000));
      }
      location.reload(); return;
    }
    updState = 'failed'; updError = d.error || 'unknown error';
  } catch(e){ updState = 'failed'; updError = String(e); }
  renderUpdate(upd);
}
