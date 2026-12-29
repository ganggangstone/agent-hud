let onboardingOpen = null;
const onboardingCopiedUntil = {};
let onboardingSignature = '';
function renderOnboarding(data, forceOpen = false){
  const host = document.getElementById('onboarding');
  if(!data || activeTab !== 'Activity') { host.replaceChildren(); onboardingSignature = ''; return; }
  const done = [data.agents.length > 0 && data.agents.every(a => a.hook === 'installed' && a.enabled === true),
    data.project_count > 0, !!data.sessions, data.group_count > 0];
  const all = done.every(Boolean), next = done.indexOf(false);
  const completedBefore = localStorage.getItem('agent-hud-onboarding-complete') === '1';
  if(all && !completedBefore){ localStorage.setItem('agent-hud-onboarding-complete', '1'); if(!forceOpen) onboardingOpen = false; }
  const hidden = localStorage.getItem('agent-hud-onboarding-hidden') === '1';
  const signature = JSON.stringify([data, lang, selectedProject, hidden, lastState?.panels.find(p => p.files)?.sync_project]);
  if(!forceOpen && signature === onboardingSignature) return;
  const focused = host.contains(document.activeElement) ? document.activeElement.dataset.obKey : null;
  host.replaceChildren(); onboardingSignature = signature;
  if(hidden) return;
  const wrapper = gcEl('div', 'card onboarding');
  const details = gcEl('details', '');
  details.open = onboardingOpen === null ? !(all || completedBefore) : onboardingOpen;
  const summary = gcEl('summary', '', t().ob_title + ' ');
  summary.appendChild(gcEl('span', 'gc-pill', t().ob_progress(done.filter(Boolean).length)));
  summary.dataset.obKey = 'summary';
  summary.onclick = () => { onboardingOpen = !details.open; };
  details.appendChild(summary);
  const close = gcEl('button', 'gc-b', t().ob_close); close.type = 'button';
  close.dataset.obKey = 'close';
  close.onclick = () => { localStorage.setItem('agent-hud-onboarding-hidden', '1'); renderOnboarding(data); };
  wrapper.appendChild(close);
  const row = (index, title, help) => {
    const section = gcEl('section', 'ob-step');
    section.appendChild(gcEl('strong', '', (done[index] ? '✓ ' : '') + title));
    if(!done[index] && index !== next) section.appendChild(gcEl('span', 'tooltag', t().ob_pending));
    if(index === next && help) section.appendChild(gcEl('p', 'gc-note', help));
    details.appendChild(section); return section;
  };
  const copy = (label, value, key, primary = false) => {
    const b = gcEl('button', 'gc-b' + (primary ? ' p' : ''), onboardingCopiedUntil[value] > Date.now() ? t().ob_copied : label); b.type = 'button';
    b.dataset.obKey = key;
    b.onclick = async () => { if(data.project && selectedProject && selectedProject !== data.project) return; try { await navigator.clipboard.writeText(value); onboardingCopiedUntil[value] = Date.now() + 4000; b.textContent = t().ob_copied; }
      catch(e) { window.prompt(label, value); } };
    return b;
  };
  const agents = row(0, t().ob_agents);
  const more = gcEl('details', 'ob-more');
  more.appendChild(gcEl('summary', '', t().ob_details));
  more.appendChild(gcEl('p', 'gc-note', t().ob_terms));
  let firstCommand = true, needsGuide = false;
  const connectionHelp = new Set();
  if(next === 0){
    if(data.agents.length) agents.appendChild(gcEl('p', 'gc-note', t().ob_agent_help));
    if(!data.agents.length) agents.appendChild(gcEl('p', 'gc-note', t().ob_no_agents));
    for(const agent of data.agents){
      if(agent.hook === 'installed' && agent.enabled === true) continue;
      const line = gcEl('div', 'ob-agent');
      line.appendChild(gcEl('span', '', agent.name || agent.id));
      if(agent.id === 'agy' && !data.project) line.appendChild(gcEl('span', '', t().ob_select_project));
      if(agent.id === 'codex' && agent.hook === 'installed' && !data.project) line.appendChild(gcEl('span', '', t().ob_codex_trust));
      if(agent.hook !== 'installed' || agent.enabled !== true){
        const command = data.commands[agent.id]?.enable || data.hook_commands?.[agent.id];
        if(command){
          line.appendChild(copy(t().ob_copy, command, 'copy-' + agent.id, firstCommand)); firstCommand = false;
          const prefix = agent.id === 'pi' ? (agent.name || agent.id) + ': ' : '';
          connectionHelp.add(prefix + (agent.id === 'pi' ? (data.commands[agent.id]?.enable ? t().ob_pi_command_help : t().ob_pi_hook_only_help) : data.commands[agent.id]?.enable ? t().ob_command_help : t().ob_hook_only_help));
          connectionHelp.add(prefix + (agent.id === 'pi' ? t().ob_pi_merge_help : agent.id === 'agy' ? t().ob_agy_merge_help : t().ob_merge_help));
        }
        needsGuide = true;
      }
      agents.appendChild(line);
    }
  }
  for(const agent of data.agents){
    if(agent.stage_requests?.reason !== 'command') continue;
    const line = gcEl('div', 'ob-agent');
    line.appendChild(gcEl('span', '', agent.name || agent.id));
    line.appendChild(gcEl('span', 'tooltag', t().ob_stage_off));
    line.appendChild(gcEl('span', 'gc-note', t().ob_stage_command));
    agents.appendChild(line);
  }
  for(const help of connectionHelp) more.appendChild(gcEl('p', 'gc-note', help));
  if(needsGuide){
    const guide = gcEl('a', '', t().activity_guide); guide.href = 'https://github.com/ganggangstone/agent-hud/blob/main/docs/specs/2026-11-30-live-activity.md#connection';
    guide.target = '_blank'; guide.rel = 'noopener noreferrer'; more.appendChild(guide);
  }
  row(1, t().ob_project, t().ob_project_help);
  row(2, t().ob_live, t().ob_live_help);
  const group = row(3, t().ob_group, t().ob_group_help);
  if(next === 3){
    const save = gcEl('button', 'gc-b p', t().ob_save); save.type = 'button'; save.disabled = !data.project || !lastState?.panels.find(p => p.files)?.sync_project || !data.enabled_skills || !!selectedProject && selectedProject !== data.project;
    if(!data.enabled_skills) save.title = t().ob_no_skills;
    save.dataset.obKey = 'save';
    save.onclick = () => { if(save.disabled) return; saveCurrentSwitchesRequest = data.project; saveFormRequest = data.project; selectTab('Skills (who can see them)'); rerender(); };
    group.appendChild(save);
    if(!data.enabled_skills) group.appendChild(gcEl('p', 'gc-note', t().ob_no_skills));
  }
  const aiSetup = copy(t().ob_ai, t().ob_prompt, 'ai'); aiSetup.id = 'agent-hud-ai-setup'; more.appendChild(aiSetup);
  more.appendChild(gcEl('p', 'gc-note', t().ob_ai_help));
  const mcp = gcEl('p', 'gc-note', t().ob_mcp + ' · ' + t().ob_mcp_help + ' ');
  const link = gcEl('a', '', t().ob_guide); link.href = 'https://github.com/ganggangstone/agent-hud/blob/main/docs/' + (lang === 'ko' ? 'GUIDE.ko.md#mcp로-에이전트-연결' : 'GUIDE.md#connect-an-agent-with-mcp'); link.target = '_blank'; link.rel = 'noopener noreferrer';
  link.dataset.obKey = 'mcp'; mcp.appendChild(link); more.appendChild(mcp); details.appendChild(more); wrapper.appendChild(details); host.appendChild(wrapper);
  if(focused) host.querySelector(`[data-ob-key="${focused}"]`)?.focus();
}
let stateRequest = 0;
let lastStateResponse = 0;
let refreshFailures = 0;
function renderRefreshStatus(){
  const banner = document.getElementById('refreshStatus');
  banner.hidden = refreshFailures < 2;
  banner.textContent = t().refresh_disconnected;
}
function renderDamagedFiles(state){
  const banner = document.getElementById('damagedStatus');
  const paths = state?.damaged_files || [];
  banner.hidden = !paths.length;
  banner.textContent = paths.map(path => t().damaged_file(path, state.damaged_backups?.[path])).join('\n');
}
let lastState = null, lastStateUrl = '';
const stateInFlight = new Map();
// 탭을 누르면 서버 응답을 기다리지 않고 마지막으로 받은 상태로 본문을 바로 그린다.
function paintBody(d, force = true){
  const sp = d.panels.find(p => p.tokens) || {};
  const app = document.getElementById('app');
  // 탭 안의 드롭다운이나 입력 칸을 쓰는 중이면 이번 갱신은 건너뛴다. 다시 그리면 그 요소가
  // 새것으로 바뀌어, 펼쳐 둔 "플러그인 또는 스킬 추가" 목록이 몇 초 만에 닫힌다.
  const busy = document.activeElement;
  const panel = d.panels.find(panel => panel.title === activeTab);
  const project = panel?.project_dir || '';
  const overviewGroups = activeTab === 'Activity'
    ? d.panels.find(p => p.title === 'Groups' && p.project_dir === project) : null;
  const instructionPanel = d.panels.find(p => p.files), groupPanel = d.panels.find(p => p.groups);
  const activityState = activeTab === 'Activity'
    ? JSON.stringify([lang, panel, panel && overviewModel(d, panel, overviewGroups, sp), d.onboarding, ovEventsOpen, openActivityConnection])
    : activeTab === 'Worktrees'
    ? JSON.stringify([lang, panel, sp.worktrees, wtbView, wtbRange, wtbFilter, wtbSelected, wtbEndedOpen, wtbIdleOpen, wtbGapsOpen, [...wtbSubOpen], Math.floor(Date.now() / 60000)])
    : activeTab === 'Groups'
    ? JSON.stringify([lang, panel, sp.worktrees, instructionPanel?.sync_project, selectedProject, savedSetup])
    : activeTab === 'Skills (who can see them)'
    ? JSON.stringify([lang, panel, instructionPanel, groupPanel?.groups, selectedProject, savedSetup])
    : activeTab === 'Settings'
    ? JSON.stringify([lang, groupPanel?.groups, d.onboarding])
    : JSON.stringify([lang, panel]);
  if(!force && activityState && app.dataset.activity === activityState
      && app.dataset.tab === activeTab && app.dataset.project === project) return;
  if(app.dataset.tab === activeTab && app.dataset.project === project
      && (app.querySelector('textarea') || (busy && app.contains(busy) && ['SELECT', 'INPUT'].includes(busy.tagName)))) return;
  app.dataset.activity = activityState;
  // 본문을 비우는 순간 문서 높이가 줄어 화면이 맨 위로 튄다. 같은 탭·프로젝트를 다시 그릴 때만
  // 페이지와 안쪽 가로 스크롤(도식·표) 위치를 기억해 두었다가 되돌린다. 탭·프로젝트가 바뀌면 맨 위에서 시작한다.
  const page = document.scrollingElement, scrollers = ['.wtb-dia', '.skt-wrap'];
  const inner = () => scrollers.map(s => [...(app.querySelectorAll?.(s) || [])]);
  const kept = app.dataset.tab === activeTab && app.dataset.project === project && page
    ? {x: page.scrollLeft, y: page.scrollTop, inner: inner().map(els => els.map(e => e.scrollLeft))} : null;
  app.dataset.tab = activeTab;
  app.dataset.project = project;
  currentProjectDir = project;
  for(const reason of pollingPauses) if(reason?.nodeType && app.contains(reason)) resumePolling(reason);
  app.innerHTML='';
  if(activeTab === 'Settings'){
    const c = gcEl('div', 'card wide');
    c.appendChild(gcEl('h1', '', t().ob_settings));
    const b = gcEl('button', 'gc-b', t().ob_show); b.type = 'button';
    b.onclick = () => { localStorage.removeItem('agent-hud-onboarding-hidden'); onboardingOpen = true; selectTab('Activity'); renderOnboarding(d.onboarding, true); };
    c.appendChild(b);
    const tableWrap = gcEl('div', 'skt-wrap');
    const table = gcEl('table', 'skt settings-table');
    const head = gcEl('thead', ''), header = gcEl('tr', '');
    for(const label of [t().settings_agent, t().ob_hook, t().settings_activity, t().settings_stage]) header.appendChild(gcEl('th', '', label));
    head.appendChild(header); table.appendChild(head);
    const body = gcEl('tbody', '');
    const status = (label, value) => gcEl('span', 'gc-pill ' + (value === true ? 'ok' : 'off') + (value == null ? ' settings-unknown' : ''), label);
    for(const agent of d.onboarding?.agents || []){
      const line = gcEl('tr', ''); line.appendChild(gcEl('td', '', agent.name || agent.id));
      const connection = gcEl('td', ''); connection.appendChild(status(t()[agent.hook === 'installed' ? 'ob_installed' : agent.hook === 'unknown' ? 'ob_unknown' : 'ob_missing'], agent.hook === 'unknown' ? null : agent.hook === 'installed')); line.appendChild(connection);
      const activity = gcEl('td', ''); activity.appendChild(status(t()[agent.enabled === true ? 'ob_observe_on' : agent.enabled === false ? 'ob_observe_off' : 'ob_observe_unknown'], agent.enabled)); line.appendChild(activity);
      const stage = gcEl('td', '');
      if(agent.stage_requests){
        stage.appendChild(status(t()[agent.stage_requests.enabled ? 'ob_stage_on' : 'ob_stage_off'], agent.stage_requests.enabled));
        if(agent.stage_requests.reason) stage.appendChild(gcEl('div', 'gc-note', t()['ob_stage_' + agent.stage_requests.reason]));
      }
      else { const na = gcEl('span', 'settings-unknown', '—'); na.title = t().settings_stage_na; stage.appendChild(na); }
      line.appendChild(stage); body.appendChild(line);
    }
    table.appendChild(body); tableWrap.appendChild(table); c.appendChild(gcEl('h2', 'settings-heading', t().settings_agents)); c.appendChild(tableWrap);
    const group = d.panels.find(panel => panel.groups)?.groups?.find(item => item.assigned);
    if(group && typeof groupAgentLines === 'function'){
      const comparison = groupAgentLines(group);
      if(comparison) c.appendChild(comparison);
    }
    app.appendChild(c);
  }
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
}
// 첫 /api/state 응답이 오기 전까지만 보이는 자리표시. paintBody·renderSidebarList가 비우므로 이후엔 다시 나오지 않는다.
function showLoading(){
  const mk = () => Object.assign(document.createElement('div'), {className: 'dim', textContent: t().loading});
  document.getElementById('app').appendChild(mk());
  document.getElementById('sidebar').querySelector('.sb-list')?.appendChild(mk());
}
async function tick(){
  const periodic = arguments[0] === true;
  prunePollingPauses();
  if(pollingPauses.size) return;
  const request = ++stateRequest;
  const url = stateUrl();
  stateInFlight.set(url, (stateInFlight.get(url) || 0) + 1);
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 60000);
  try {
    const r = await fetch(url, {signal: controller.signal});
    if(!r.ok) throw new Error('state request failed');
    const d = await r.json();
    if(url !== stateUrl() || request < lastStateResponse) return;
    lastStateResponse = request;
    const upd = d.panels.find(p => p.panel === 'update');
    renderUpdate(upd); renderOldService(upd);
    const sp = d.panels.find(p => p.tokens) || {};
    lastLoad = sp.load || null;
    lastInstructions = d.panels.find(p => p.title === 'Instructions & agents (read-only)') || null;
    renderHeadline();
    if(upd) renderFeedback(upd);
    renderSidebar(d.panels.find(p => p.known_projects) || {known_projects: [], project_dir: selectedProject});
    renderTopBar();
    lastState = d; lastStateUrl = url;
    const pr = d.proc || {};
    document.getElementById('tsText').textContent = t().updated + new Date(d.ts*1000).toLocaleTimeString() +
      (pr.mb ? ` · ${t().usage(pr.mb, pr.cpu)}` : '');
    renderDamagedFiles(d);
    renderOnboarding(d.onboarding);
    paintBody(d, !periodic);
    wtbToastApprovals(d);
    refreshFailures = 0; renderRefreshStatus();
  } catch(e) {
    if(url === stateUrl() && request >= lastStateResponse){
      lastStateResponse = request; refreshFailures++; renderRefreshStatus();
    }
    if(!controller.signal.aborted) throw e;
  } finally {
    clearTimeout(timeout);
    const remaining = stateInFlight.get(url) - 1;
    if(remaining) stateInFlight.set(url, remaining); else stateInFlight.delete(url);
  }
}

// 갱신 주기는 사용자가 정한다. 3초는 켜두고 보는 화면에는 과할 수 있고,
// 파일을 계속 읽는 일이라 조용히 두고 싶을 때도 있다.
const PERIODS = [1, 3, 10, 30, 60, 0];
let period = +(localStorage.getItem('agent-hud-period') ?? 3);
let timer = null;
async function periodicTick(){
  if(stateInFlight.has(stateUrl())) return;
  try { await tick(true); } catch(e) { /* 다음 주기에 다시 시도한다. */ }
}
function applyPeriod(){
  if(timer) clearInterval(timer);
  timer = period > 0 ? setInterval(periodicTick, period * 1000) : null;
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
