function overviewGroupState(groups){
  const group = groups?.groups.find(candidate => candidate.assigned);
  const status = group?.status;
  if(!groups?.assigned) return 'overview_no_group';
  if(status?.error || status?.last_apply === 'partial') return 'overview_group_partial';
  if(status?.instructions === 'conflict') return 'group_instructions_conflict';
  if(status?.definition === 'stale') return 'group_definition_stale';
  if(status?.instructions === 'pending') return 'group_instructions_pending';
  // agy 의 지침(AGENTS.override.md 프로젝트)은 다시 적용해도 고쳐지지 않으므로 개요를 붉게 하지 않는다. 링크 누락과 실행 명령 필요는 본다.
  const outcome = Object.entries(group?.disk_outcome || {});
  if(outcome.some(([agent, check]) => check.missing.length || (agent !== 'Antigravity' && check.instructions === false)))
    return 'disk_missing';
  if(outcome.some(([, check]) => check.needs_dir?.length)) return 'overview_group_cmd';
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
      plugins: (group?.members || []).filter(m => m.kind === 'plugin' && m.mode !== 'exclude').length,
      skills: (group?.members || []).filter(m => m.kind === 'skill' && m.mode !== 'exclude').length,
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
function renderOverview(container, activity, groups, m, onboarding){
  if(!activity.registered){ renderActivity(container, activity, onboarding); return; }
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
      assignSet(m.group.name, apply, 'repo', undefined, t().group_repo_confirm(label, m.group.name));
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
  renderActivity(live, activity, onboarding);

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
function renderActivity(container, panel, onboarding){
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
      renderActivity(container, panel, onboarding);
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
      if(!enabled) ex.appendChild(gcEl('p', 'gc-note', t().ob_terms + ' ' + (id === 'pi' ? t().ob_pi_command_help + ' ' + t().ob_pi_merge_help : t().ob_command_help + ' ' + (id === 'agy' ? t().ob_agy_merge_help : t().ob_merge_help))));
      if(id === 'codex' && onboarding?.project === panel.project_dir && onboarding.agents?.some(a => a.id === 'codex' && a.hook === 'installed')) ex.appendChild(gcEl('p', 'gc-note', t().ob_codex_trust));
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
      more.onclick = () => { ovEventsOpen = !ovEventsOpen; renderActivity(container, panel, onboarding); };
      line.appendChild(more);
    }
    container.appendChild(line);
  }
}

