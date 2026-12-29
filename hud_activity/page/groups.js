// ---- 그룹 탭 (#54): 카드 격자 ----
let saveFormRequest = '';
let saveCurrentSwitchesRequest = '';   // 스킬 탭이 저장 폼을 바로 열 프로젝트
// 열려 있는 워크트리 메뉴. 갱신으로 카드를 다시 그려도 열린 채 유지하려고 key를 둔다.
const groupMenu = {key: '', wrap: null, trigger: null, menu: null, autoError: null, errorNode: null};
function closeGroupMenu(){
  if(groupMenu.menu) groupMenu.menu.hidden = true;
  if(groupMenu.trigger) groupMenu.trigger.ariaExpanded = 'false';
  groupMenu.key = ''; groupMenu.wrap = groupMenu.trigger = groupMenu.menu = groupMenu.errorNode = null; groupMenu.autoError = null;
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
// 펼친 플러그인·플러그인 밖 스킬. 갱신으로 카드를 다시 그려도 펼친 채 유지한다.
const groupOpen = new Set();
function groupFold(key, label, body, summary, text){
  const b = gcEl('button', 'gc-fold'); b.type = 'button'; b.ariaLabel = label;
  const draw = () => {
    const open = groupOpen.has(key);
    b.textContent = (open ? '▾' : '▸') + (text ? ' ' + text : ''); b.ariaExpanded = String(open);
    body.hidden = !open; if(summary) summary.hidden = open;
  };
  b.onclick = () => { if(groupOpen.has(key)) groupOpen.delete(key); else groupOpen.add(key); draw(); };
  draw();
  return b;
}
function groupModeSeg(current, lockAlways, noManual, offTip, pick){
  return segControl([
    {key: 'always', label: t().on, disabled: !!lockAlways, title: lockAlways ? t().skill_manual_md_tip : ''},
    {key: 'manual', label: t().manual, cls: 'm', disabled: !!noManual, title: noManual ? t().member_whole_tip : ''},
    {key: 'exclude', label: t().off, cls: 'x', title: offTip}], current, pick);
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
      assignSet(name, trigger, 'repo', name ? undefined : g.name, t().group_repo_confirm(label, g.name));
    };
    menu.appendChild(b);
  };
  item(t().group_repo_apply(repoCount), g.name, true);
  item(t().group_repo_clear(repoCount), '', worktrees.task_group === g.name || !!g.assigned);
  const eligible = worktrees.task_group === g.name;
  const auto = gcEl('button', 'gc-mi', (eligible && worktrees.group_auto ? '✓ ' : '') + t().group_auto_label);
  auto.type = 'button'; auto.role = 'menuitemcheckbox'; auto.ariaChecked = String(eligible && !!worktrees.group_auto); auto.disabled = !eligible;
  const errorLine = gcEl('p', 'gc-miss'); errorLine.role = 'alert'; errorLine.hidden = true;
  const showError = raw => {
    const messages = {'no group assigned': 'group_auto_unavailable', 'select a repository checkout root': 'group_auto_root_error', 'could not read worktree list': 'group_auto_list_error'};
    const code = messages[raw] || 'group_auto_error';
    const display = node => { if(node){ node.textContent = t()[code]; node.title = raw; node.hidden = false; } };
    display(errorLine);
    if(groupMenu.key === key){ groupMenu.autoError = {code, raw}; display(groupMenu.errorNode); }
  };
  auto.onclick = async () => {
    if(auto.disabled || currentProjectDir !== p.project_dir || (selectedProject && selectedProject !== p.project_dir)) return;
    auto.disabled = true; errorLine.hidden = true;
    if(groupMenu.key === key) groupMenu.autoError = null;
    let result;
    try { result = await worktreeRequest('group_auto', p.project_dir, {enabled: !worktrees.group_auto}); }
    catch(e){ showError(String(e)); auto.disabled = false; return; }
    if(!result.ok){ showError(result.error || ''); auto.disabled = false; return; }
    closeGroupMenu();
    try { await tick(); } catch(e) { /* 다음 갱신에서 다시 확인한다. */ }
  };
  menu.appendChild(auto); menu.appendChild(errorLine);
  if(groupMenu.key === key && groupMenu.autoError){
    errorLine.textContent = t()[groupMenu.autoError.code]; errorLine.title = groupMenu.autoError.raw; errorLine.hidden = false;
  }
  if(!eligible) menu.appendChild(gcEl('p', 'dim', t().group_auto_unavailable));
  menu.appendChild(gcEl('p', 'dim', t().group_auto_reopen));
  if(eligible && worktrees.group_auto){
    const help = rememberDetails(gcEl('details', ''), 'group-auto:' + key); help.append(gcEl('summary', '', t().group_auto_help_title), gcEl('p', 'dim', t().group_auto_help)); menu.appendChild(help);
  }
  trigger.onclick = () => {
    if(groupMenu.key === key){ closeGroupMenu(); return; }
    closeGroupMenu();
    Object.assign(groupMenu, {key, wrap, trigger, menu, errorNode: errorLine});
    menu.hidden = false; trigger.ariaExpanded = 'true';
    menu.children[0]?.focus?.();
  };
  const open = groupMenu.key === key;
  if(open) Object.assign(groupMenu, {wrap, trigger, menu, errorNode: errorLine});
  menu.hidden = !open; trigger.ariaExpanded = String(open);
  wrap.append(trigger, menu);
  return wrap;
}
function groupSkillMode(skill){
  return skill.mode === 'exclude' ? 'exclude' : skill.manual_only ? 'manual' : skill.plugin_skill ? 'always' : skill.mode;
}
function groupMemberRow(p, g, m, fold, summary){
  const row = gcEl('div', 'gc-m');
  if(fold) row.appendChild(fold);
  const dot = gcEl('span', 'gc-dot ' + (m.on ? 'on' : 'off'));
  dot.title = m.mode === 'exclude' ? t().off : m.kind === 'plugin' && !m.split ? t().member_plugin_tip : t().member_skill_tip;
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
  if(m.missing){
    right.appendChild(Object.assign(gcEl('span', 'gc-miss', t().group_gone), {title: t().group_gone_tip(m.name)}));
  } else if(m.kind === 'plugin'){
    right.appendChild(segControl([{key: 'always', label: t().on}, {key: 'exclude', label: t().off, cls: 'x'}], m.mode,
      key => editGroup(key, g.name, m.name, m.kind)));
  } else {
    // 플러그인째 켜지는 스킬은 「이름 칠 때만」이 안 되고, SKILL.md가 이름 호출 전용인 스킬은 「항상」이 될 수 없다.
    const noManual = m.plugin_skill && !m.manual_only;
    const current = groupSkillMode(m);
    right.appendChild(groupModeSeg(current, m.manual_only, noManual, m.plugin_skill ? t().member_plugin_skill_off_tip : '',
      key => editGroup(m.plugin_skill && key === 'manual' ? 'always' : key, g.name, m.name, m.kind)));
  }
  const rm = gcEl('button', 'gc-x', t().remove); rm.type = 'button';
  rm.title = t().remove_tip(m.name, g.name); rm.ariaLabel = rm.title;
  rm.onclick = () => { if(confirm(t().remove_confirm(m.name, g.name))) editGroup('remove', g.name, m.name, m.kind); };
  right.appendChild(rm);
  if(summary) row.appendChild(summary);
  row.appendChild(right);
  return row;
}
// 구성원 플러그인 속 스킬. 스킬을 하나라도 따로 정하면 플러그인을 끄고 스킬만 연결한다.
function groupPluginRows(p, g, m){
  if(!m.skills?.length) return [groupMemberRow(p, g, m)];
  const list = gcEl('div', 'gc-sub');
  for(const s of m.skills){
    const line = gcEl('div', 'gc-s');
    const current = groupSkillMode(s);
    const right = gcEl('span', 'gc-mr');
    if(s.missing) right.appendChild(Object.assign(gcEl('span', 'gc-miss', t().group_gone), {title: t().group_gone_skill_tip}));
    // 이름 호출 전용 스킬은 설정 없이도 이름 칠 때만이라, 다시 담을 때 always를 보낸다
    right.appendChild(groupModeSeg(current, s.manual_only, false, '',
      key => editGroup(s.manual_only && key === 'manual' ? 'always' : key, g.name, s.name, 'skill', undefined, undefined, m.name)));
    if(s.alias && s.mode !== 'exclude') right.appendChild(Object.assign(gcEl('span', 'gc-src', t().group_alias(s.alias)), {title: t().group_alias_tip(s.name)}));
    line.append(gcEl('span', 'gc-mn', s.name), right);
    list.appendChild(line);
  }
  const count = mode => m.skills.filter(s => s.mode === mode).length;
  const changed = [['manual', t().manual], ['exclude', t().off]].filter(([mode]) => count(mode))
    .map(([mode, label]) => `${label} ${count(mode)}`).join(' · ');
  const summary = gcEl('span', 'gc-src', changed);
  const fold = groupFold(JSON.stringify([p.project_dir, g.name, m.name]), m.name, list, summary);
  const out = [groupMemberRow(p, g, m, fold, summary)];
  if(m.split){
    const parts = m.parts.length ? ' ' + t().group_split_parts(m.parts.join(', ')) : '';
    out.push(gcEl('div', 'gc-note', t().group_split_note(m.name.split('@')[0]) + parts));
  }
  out.push(list);
  return out;
}
// 그룹에 없는 플러그인 밖 스킬. 「제외」로 보이고, 고르면 구성원으로 담는다.
function groupLooseRows(p, g){
  const names = new Set(g.members.filter(m => m.kind === 'skill').map(m => m.name));
  const rest = (p.loose_skills || []).filter(s => !names.has(s.name));
  if(!rest.length) return [];
  const list = gcEl('div', 'gc-sub');
  for(const s of rest){
    const line = gcEl('div', 'gc-s');
    const right = gcEl('span', 'gc-mr');
    if(s.source) right.appendChild(gcEl('span', 'gc-src', s.label));
    right.appendChild(groupModeSeg('exclude', s.manual_only, false, '', async key => {
      await editGroup('add', g.name, s.name, 'skill', s.source || undefined);
      if(key === 'manual') await editGroup('manual', g.name, s.name, 'skill');
    }));
    line.append(gcEl('span', 'gc-mn', s.name), right);
    list.appendChild(line);
  }
  const head = gcEl('div', 'gc-m gc-loose');
  const label = t().group_loose(rest.length);
  head.appendChild(groupFold(JSON.stringify([p.project_dir, g.name, '']), label, list, null, label));
  return [head, list];
}
// 적용·다시 적용 확인창. 나눠 켜는 플러그인은 「항상」이 아니라 「스킬만 연결」로 적는다.
function groupConfirm(g, project){
  const on = (g.members || []).filter(m => m.mode !== 'exclude' && !m.missing);
  const plugins = on.filter(m => m.kind === 'plugin');
  const gone = (g.members || []).filter(m => m.mode !== 'exclude' && m.missing).map(m => m.name);
  const modes = {always: [], manual: [], exclude: [...(g.confirm_excluded_skills || [])]};
  const add = (name, mode) => { if(!modes[mode].includes(name)) modes[mode].push(name); };
  for(const member of g.members || []){
    if(member.missing) continue;
    if(member.kind === 'skill') add(member.name, groupSkillMode(member));
    if(member.kind === 'plugin') for(const skill of member.skills || []){
      if(skill.missing) continue;
      add(`${member.name}: ${skill.alias || skill.name}`, member.mode === 'exclude' ? 'exclude' : groupSkillMode(skill));
    }
  }
  return t().assign_confirm(g.name, project, plugins.filter(m => !m.split).map(m => m.name).join(', ') || '-',
    on.filter(m => m.kind === 'skill').length, !!g.instructions,
    plugins.filter(m => m.split).map(m => t().group_split_count(m.name, m.skills.filter(s => s.mode !== 'exclude' && !s.missing).length)).join(', '))
    + '\n\n' + t().confirm_skill_modes(modes.always.join(', ') || '-', modes.manual.join(', ') || '-', modes.exclude.join(', ') || '-')
    + (g.confirm_claude_managed === false ? '\n' + t().confirm_claude_unmanaged : '')
    + (gone.length ? '\n\n' + t().assign_confirm_gone(gone.join(', ')) : '');
}
function groupAddSelect(p, g){
  const trigger = gcEl('button', 'gc-add', t().add_member_ph); trigger.type = 'button';
  trigger.onclick = () => openGroupAdd(p, g, trigger);
  return trigger;
}
function openGroupAdd(p, g, trigger){
  const overlay = gcEl('div', 'agy-overlay'), dialog = gcEl('div', 'agy-dialog ga-dialog');
  dialog.setAttribute('role', 'dialog'); dialog.setAttribute('aria-modal', 'true');
  const title = gcEl('h2', '', t().ga_title(g.name)); title.id = 'group-add-title'; dialog.setAttribute('aria-labelledby', title.id);
  const search = gcEl('input', 'ga-search'); search.type = 'search'; search.placeholder = t().ga_search; search.setAttribute('aria-label', t().ga_search);
  const rec = gcEl('div', 'ga-recent'), list = gcEl('div', 'ga-list'), selectedView = gcEl('button', 'gc-b ga-selected'); selectedView.type = 'button';
  const hint = gcEl('p', 'ga-hint', t().ga_hint), footer = gcEl('div', 'ga-footer'), modeBox = gcEl('span', 'skt-seg');
  const warning = gcEl('p', 'gc-miss'); warning.role = 'alert'; warning.hidden = true;
  const cancel = gcEl('button', 'gc-b', t().agy_cancel), add = gcEl('button', 'gc-b p'); cancel.type = add.type = 'button';
  const candidates = p.add_candidates || [], selected = new Map(); let mode = 'always', onlySelected = false;
  const key = item => item.kind + ':' + item.name;
  const here = item => (g.members || []).some(m => m.kind === item.kind && m.name === item.name);
  const close = () => { overlay.remove(); resumePolling(overlay); trigger.focus(); };
  const toggle = item => { const k = key(item); if(selected.get(k) === item) selected.delete(k); else selected.set(k, item); draw(); };
  const drawMode = () => {
    modeBox.replaceChildren();
    for(const value of ['always', 'manual']){
      const b = gcEl('button', value === mode ? 'is-on' + (value === 'manual' ? ' m' : '') : '', value === 'always' ? t().on : t().manual);
      b.type = 'button'; b.onclick = () => { mode = value; drawMode(); modeBox.children[value === 'always' ? 0 : 1].focus(); }; modeBox.appendChild(b);
    }
  };
  const draw = () => {
    const query = search.value.trim().toLowerCase();
    const matches = item => (item.name + ' ' + (item.description || '') + ' ' + (item.label || '')).toLowerCase().includes(query);
    const recommended = [];
    for(const name of p.recent_skills || []){
      const item = candidates.find(x => x.kind === 'skill' && x.name === name && !here(x));
      if(item && !recommended.some(x => x.name === name)) recommended.push(item);
      if(recommended.length === 5) break;
    }
    rec.replaceChildren(); rec.hidden = !recommended.length || !!query || onlySelected;
    if(!rec.hidden){
      rec.appendChild(gcEl('strong', '', t().ga_recent));
      for(const item of recommended){ const b = gcEl('button', 'gc-b' + (selected.get(key(item)) === item ? ' p' : ''), item.name); b.type = 'button'; b.onclick = () => { toggle(item); search.focus(); }; rec.appendChild(b); }
      const all = gcEl('button', 'gc-b', t().ga_all); all.type = 'button'; all.onclick = () => { for(const item of recommended) selected.set(key(item), item); draw(); search.focus(); }; rec.append(all, gcEl('small', '', t().ga_recent_note));
    }
    list.replaceChildren(); let total = 0;
    for(const kind of ['plugin', 'skill']){
      const rows = candidates.filter(item => item.kind === kind && matches(item) && (!onlySelected || selected.get(key(item)) === item));
      if(!rows.length) continue;
      list.appendChild(gcEl('h3', 'ga-section', (kind === 'plugin' ? t().kind_plugin : t().kind_skill) + ' · ' + rows.length));
      for(const item of rows){
        total++; const row = gcEl('label', 'ga-row' + (here(item) ? ' disabled' : ''));
        const cb = gcEl('input'); cb.type = 'checkbox'; cb.disabled = here(item); cb.checked = selected.get(key(item)) === item; cb.dataset.key = key(item); cb.onchange = () => { toggle(item); [...list.querySelectorAll('input')].find(x => x.dataset.key === key(item))?.focus(); };
        const text = gcEl('span', 'ga-row-text'), top = gcEl('span', 'ga-row-top');
        top.append(gcEl('strong', '', item.name), gcEl('span', 'ga-badge', t()['ga_origin_' + item.origin]));
        const others = (item.groups || []).filter(name => name !== g.name);
        if(others.length) top.appendChild(gcEl('span', 'ga-badge', t().ga_other(others.join(', '))));
        if(here(item)) top.appendChild(gcEl('span', 'ga-badge', t().ga_here));
        text.append(top); if(item.label && candidates.filter(x => x.kind === item.kind && x.name === item.name).length > 1) text.appendChild(gcEl('small', '', item.label));
        if(item.description){ const description = gcEl('small', 'ga-description', item.description); description.title = item.description; text.appendChild(description); }
        row.append(cb, text); list.appendChild(row);
      }
    }
    if(!total) list.appendChild(gcEl('p', 'ga-hint', t().ga_none));
    const hidden = [...selected.values()].filter(item => !matches(item)).length;
    selectedView.hidden = !hidden && !onlySelected; selectedView.textContent = onlySelected ? t().ga_show_all : t().ga_selected(selected.size);
    add.textContent = t().ga_add(selected.size); add.disabled = !selected.size;
  };
  selectedView.onclick = () => { onlySelected = !onlySelected; if(onlySelected) search.value = ''; draw(); };
  search.oninput = () => { onlySelected = false; draw(); };
  cancel.onclick = close; overlay.onclick = event => { if(event.target === overlay) close(); };
  add.onclick = async () => { warning.hidden = true; const ok = await runAction(add, () => postJSON('/api/group', {action:'add_many', group:g.name, project:p.project_dir, mode,
    members:[...selected.values()].map(item => ({kind:item.kind, name:item.name, source:item.source}))}), close, {onFailure: result => {
      if(result.error === 'plugin skills switch with their plugin'){ warning.textContent = t().ga_plugin_manual; warning.hidden = false; }
    }});
    if(ok && document.activeElement === document.body){
      const card = [...document.querySelectorAll('.gc')].find(node => node.ariaLabel === g.name);
      card?.querySelector('.gc-add')?.focus();
    }
  };
  dialog.onkeydown = event => {
    if(event.key === 'Escape'){ event.preventDefault(); close(); return; }
    const focusable = [...dialog.querySelectorAll('button:not([disabled]), input:not([disabled])')].filter(x => x.offsetParent !== null);
    if(event.key === 'Tab' && focusable.length){ const first = focusable[0], last = focusable[focusable.length - 1];
      if(event.shiftKey && document.activeElement === first){ event.preventDefault(); last.focus(); }
      else if(!event.shiftKey && document.activeElement === last){ event.preventDefault(); first.focus(); } }
    if(event.key === 'Enter' && document.activeElement?.type === 'checkbox'){ event.preventDefault(); document.activeElement.click(); return; }
    if(event.key === 'ArrowDown' || event.key === 'ArrowUp'){
      const choices = [...list.querySelectorAll('input:not([disabled])')]; if(!choices.length) return;
      const index = choices.indexOf(document.activeElement), next = event.key === 'ArrowDown' ? Math.min(index + 1, choices.length - 1) : index <= 0 ? 0 : index - 1;
      event.preventDefault(); choices[next].focus();
    }
  };
  footer.append(gcEl('span', '', t().ga_mode), modeBox, cancel, add, warning);
  dialog.append(title, search, rec, selectedView, list, hint, footer); overlay.appendChild(dialog); document.body.appendChild(overlay);
  pausePolling(overlay); drawMode(); draw(); search.focus();
}

async function editAgyPlugins(group){
  return editAgentPlugins(group, 'agy');
}
async function editCodexPlugins(group){
  return editAgentPlugins(group, 'codex');
}
async function editAgentPlugins(group, agent){
  let result;
  if(!await runAction(null, async () => { result = await postJSON('/api/agy-preview', {project: currentProjectDir, group: group.name}); return result; }, null, {refresh:false})) return;
  const el = (tag, cls, text) => { const x = document.createElement(tag); if(cls) x.className = cls; if(text !== undefined) x.textContent = text; return x; };
  const overlay = el('div', 'agy-overlay'), dialog = el('div', 'agy-dialog');
  dialog.setAttribute('role', 'dialog'); dialog.setAttribute('aria-modal', 'true');
  const field = agent + '_plugins', prefix = agent + '_plugins_';
  dialog.appendChild(el('h2', '', t()[prefix + 'title']));
  const label = el('label', 'agy-approval'), unmanaged = el('input'); unmanaged.type = 'checkbox'; unmanaged.checked = group[field] == null;
  label.append(unmanaged, document.createTextNode(' ' + t()[prefix + 'unmanaged'])); dialog.appendChild(label);
  dialog.appendChild(el('p', '', t()[prefix + 'empty']));
  const candidates = agent === 'codex' ? result.preview.codex?.inventory?.candidates || [] : result.preview.agy_plugins?.candidates || [];
  const id = item => agent === 'codex' ? item.id : item.name;
  const names = [...new Set([...candidates.map(id), ...(group[field] || [])])].sort();
  const choices = names.map(name => {
    const row = el('label', 'agy-approval'), cb = el('input'); cb.type = 'checkbox'; cb.checked = (group[field] || []).includes(name);
    const candidate = candidates.find(item => id(item) === name);
    const disabled = candidate && (agent === 'codex' ? candidate.user_enabled === false : candidate.disabled);
    row.append(cb, document.createTextNode(' ' + name + (disabled ? ` · ${t().agy_global_off}` : '') + (candidate?.reason ? ` · ${agyReason(candidate.reason)}` : ''))); dialog.appendChild(row);
    return {name, cb};
  });
  const update = () => { for(const choice of choices) choice.cb.disabled = unmanaged.checked; };
  unmanaged.onchange = update; update();
  for(const warning of (agent === 'codex' ? result.preview.codex?.warnings : result.preview.agy_plugins?.warnings) || []) dialog.appendChild(el('p', 'agy-warning', agyReason(warning)));
  const actions = el('div', 'agy-actions'), cancel = el('button', 'gc-b', t().agy_cancel), save = el('button', 'gc-b p', t().agy_plugins_save);
  cancel.type = save.type = 'button'; cancel.onclick = () => overlay.remove();
  save.onclick = async () => {
    const selection = unmanaged.checked ? null : choices.filter(x => x.cb.checked).map(x => x.name);
    await runAction(save, () => postJSON('/api/group', {action: field, group: group.name, [field]: selection, project: currentProjectDir}), () => overlay.remove());
  };
  actions.append(cancel, save); dialog.appendChild(actions); overlay.appendChild(dialog); document.body.appendChild(overlay); cancel.focus();
}
function renderGroupCard(p, g, newGroup, repoCount, worktrees){
  const card = gcEl('section', 'gc' + (g.assigned ? ' cur' : '')); card.ariaLabel = g.name;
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
      assignSet('', apply, undefined, undefined, t().unassign_confirm(g.name, p.project_dir));
    } else assignSet(g.name, apply, undefined, undefined, groupConfirm(g, p.project_dir));
  };
  const editAgy = gcEl('button', 'gc-b', t().agy_plugins_edit); editAgy.type = 'button';
  editAgy.onclick = () => editAgyPlugins(g);
  const editCodex = gcEl('button', 'gc-b', t().codex_plugins_edit); editCodex.type = 'button';
  editCodex.onclick = () => editCodexPlugins(g);
  btns.append(edit, editAgy, editCodex, apply);
  if(repoCount) btns.appendChild(groupWorktreeMenu(p, g, repoCount, worktrees));
  head.appendChild(btns);
  card.appendChild(head);
  renderGroupOutcome(card, g, p.project_dir);

  const body = gcEl('div', 'gc-body');
  if(!g.members.length) body.appendChild(gcEl('div', 'gc-m gc-empty', t().group_empty_note));
  for(const m of g.members) body.append(...(m.kind === 'plugin' ? groupPluginRows(p, g, m) : [groupMemberRow(p, g, m)]));
  body.append(...groupLooseRows(p, g));
  body.appendChild(groupAddSelect(p, g));
  if(g.override_drift?.length){
    const note = gcEl('div', 'gc-note');
    const label = v => ({always: t().on, manual: t().manual, exclude: t().off})[v] || v;
    note.appendChild(gcEl('div', '', t().group_drift));
    for(const d of g.override_drift) note.appendChild(gcEl('div', '', t().group_drift_line(d.name, label(d.actual), label(d.expected))));
    body.appendChild(note);
  }
  if(g.split_blocked) body.appendChild(gcEl('div', 'gc-note', t().group_split_blocked));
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
  const lines = groupAgentLines(g);
  if(lines) body.appendChild(lines);
  card.appendChild(body);
  return card;
}
// 에이전트마다 그룹이 칸별로 어떻게 되는지. 칸 상태는 서버(_group_agent_status)가 정한다:
// auto 자동 적용 · done 이미 충족 · none 대상 없음 · missing 누락 · cmd 실행 명령 필요 · unmanaged 관리 제외 · stale 다시 적용 필요 · unsupported HUD 미적용.
// agy 실측 버전은 서버의 AGY_VERSIONS를 사용한다(대화형 화면은 미확인).
function groupAgentLines(g){
  if(!g.cells) return null;
  const names = {visible: t().group_cell_visible, exclude: t().group_cell_exclude, bundled: t().group_cell_bundled, manual: t().group_cell_manual, plugin: t().group_cell_plugin};
  const tips = {
    cmd: {Codex: t().group_tip_codex_cmd, Antigravity: t().group_tip_agy_cmd}, unsupported: t().group_tip_none,
    unmanaged: t().group_tip_unmanaged, stale: t().group_tip_stale, missing: t().group_tip_missing,
  };
  const note = gcEl('div', 'gc-note');
  note.appendChild(gcEl('div', '', t().group_agents));
  for(const [agent, row] of Object.entries(g.cells)){
    const line = gcEl('div', '');
    line.appendChild(document.createTextNode(`${agent} — `));
    Object.entries(row).forEach(([cell, state], i) => {
      if(i) line.appendChild(document.createTextNode(' · '));
      const el = gcEl('span', '', `${names[cell]} ${t()['group_state_' + state]}`);
      const tip = state === 'cmd' ? tips.cmd[agent] : tips[state];
      if(tip) el.title = tip;
      if(agent === 'Codex' && cell === 'bundled' && (state === 'unknown' || state === 'trust')){
        el.appendChild(gcEl('span', '', ` (${state === 'unknown' ? t().codex_builtin_unknown_help : t().codex_trust_help})`));
      }
      line.appendChild(el);
    });
    if(agent === 'Antigravity') line.appendChild(gcEl('span', '', ` (${t().agy_inline_basis})`));
    note.appendChild(line);
  }
  for(const detail of g.agy_detail?.missing || []){
    const line = gcEl('div', 'gc-miss');
    line.textContent = [t().agy_missing_detail, detail.path, (detail.names || []).join(', '),
      ...(detail.reasons || []).map(agyReason)].filter(Boolean).join(' · ');
    note.appendChild(line);
  }
  for(const item of g.agy_detail?.unhideable || []){
    note.appendChild(gcEl('div', 'gc-miss', `${t().agy_unhideable} · ${item.name} · ${item.path} · ${t()[item.reason === 'cli_global' ? 'agy_cli_global' : 'agy_plugin_skill']}`));
  }
  for(const name of g.codex_detail?.protected || []) note.appendChild(gcEl('div', 'gc-miss', `Codex · ${name} · ${t().codex_protected}`));
  for(const path of g.codex_detail?.ancestor_configs || []) note.appendChild(gcEl('div', 'gc-miss', `Codex · ${path} · ${t().codex_ancestor_warning}`));
  if(g.codex_detail?.blocked) note.appendChild(gcEl('div', 'gc-miss', `Codex · ${g.codex_detail.path} · ${agyReason(g.codex_detail.blocked)}`));
  for(const name of g.codex_detail?.not_found || []) note.appendChild(gcEl('div', 'gc-miss', `Codex · ${name} · ${t().codex_plugin_missing}`));
  for(const name of g.codex_detail?.unsupported || []) note.appendChild(gcEl('div', 'gc-miss', `Codex · ${name} · ${t().codex_plugin_unverified}`));
  for(const item of g.codex_detail?.remaining_builtin || []) note.appendChild(gcEl('div', 'gc-miss', `Codex · ${item.name} · ${item.path} · ${t().codex_builtin_remaining}`));
  note.appendChild(gcEl('div', '', `${t().group_agents_basis} ${g.agy_versions ? `Antigravity ${g.agy_versions}` : ''}`));
  return note;
}
function chooseFirstGroupMember(plugins, skills){
  return new Promise(resolve => {
    const overlay = gcEl('div', 'agy-overlay'), dialog = gcEl('div', 'agy-dialog');
    dialog.setAttribute('role', 'dialog'); dialog.setAttribute('aria-modal', 'true');
    dialog.appendChild(gcEl('h2', '', t().new_group_first_prompt));
    const input = gcEl('input', ''); input.type = 'text'; input.placeholder = t().new_group_type;
    dialog.appendChild(input);
    const finish = value => { overlay.remove(); resolve(value); };
    for(const name of [...new Set([...plugins, ...skills])].sort()){
      const choice = gcEl('button', 'gc-b', name); choice.type = 'button'; choice.onclick = () => finish(name); dialog.appendChild(choice);
    }
    const actions = gcEl('div', 'agy-actions');
    const cancel = gcEl('button', 'gc-b', t().agy_cancel), blank = gcEl('button', 'gc-b', t().new_group_blank), next = gcEl('button', 'gc-b p', t().new_group_continue);
    cancel.type = blank.type = next.type = 'button';
    cancel.onclick = () => finish(null); blank.onclick = () => finish(''); next.onclick = () => finish(input.value.trim());
    actions.append(cancel, blank, next); dialog.appendChild(actions); overlay.appendChild(dialog); document.body.appendChild(overlay); input.focus();
  });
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
  newBtn.onclick = async () => {
    const name = prompt(t().new_group_name_prompt);
    if(!name) return;
    if(c.querySelector('textarea')) return;
    const choice = await chooseFirstGroupMember(p.all_plugins || [], p.all_skills || []);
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
    newBtn.disabled = true; newBtn.textContent = t().group_saving;
    try { await editGroup('add', name.trim(), first, isPlugin ? 'plugin' : 'skill', source); }
    finally { newBtn.disabled = false; newBtn.textContent = t().new_group; }
  };
  ctl.appendChild(newBtn);
  head.appendChild(ctl);
  c.append(head, gcEl('p', 'gc-lead', t().groups_guide));
  const guide = rememberDetails(gcEl('details', ''), 'groups-guide:' + p.project_dir); guide.append(gcEl('summary', '', t().ob_details), gcEl('p', 'gc-note', t().groups_guide_detail)); c.appendChild(guide);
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
    if(p.title === 'Activity') renderOverview(c, p, overviewGroups, overviewModel(d, p, overviewGroups, sp), d.onboarding);
    else if(p.title === 'Groups') renderGroupsTab(c, p, d, sp);
    else if(p.title === 'Worktrees') renderWorktreeBoard(c, p, sp.worktrees);
    else if(p.files){
      renderInstructionsTab(c, p);
    } else {
      renderSkillsTab(c, p, d);
    }
}
