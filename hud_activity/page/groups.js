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
  dot.title = m.mode === 'exclude' ? t().off : m.kind === 'plugin' ? t().member_plugin_tip : t().member_skill_tip;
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
  // 플러그인과 플러그인 스킬은 플러그인째 켜고 끄고, SKILL.md가 이름 호출 전용인 스킬은 「항상」이 될 수 없다.
  const whole = m.kind === 'plugin' || m.plugin_skill;
  const noManual = whole && !m.manual_only;
  const current = m.mode === 'exclude' ? 'exclude' : m.manual_only ? 'manual' : whole ? 'always' : m.mode;
  right.appendChild(segControl([
    {key: 'always', label: t().on, disabled: !!m.manual_only, title: m.manual_only ? t().skill_manual_md_tip : ''},
    {key: 'manual', label: t().manual, cls: 'm', disabled: noManual, title: noManual ? t().member_whole_tip : ''},
    {key: 'exclude', label: t().off, cls: 'x', title: m.plugin_skill ? t().member_plugin_skill_off_tip : ''}], current,
    key => editGroup(whole && key === 'manual' ? 'always' : key, g.name, m.name, m.kind)));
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
  const applied = g.members.filter(m => m.mode !== 'exclude');
  const plugins = applied.filter(m => m.kind === 'plugin');
  const skills = applied.filter(m => m.kind === 'skill');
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
