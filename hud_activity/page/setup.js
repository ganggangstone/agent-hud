function renderInstructionSync(container, panel){
  if(!panel.sync_project || (selectedProject && selectedProject !== panel.project_dir)) return;
  const button = document.createElement('button'); button.className = 'btn';
  button.textContent = t().instruction_sync_copy;
  button.onclick = async () => {
    if(selectedProject && selectedProject !== panel.project_dir) return;
    const request = t().instruction_sync_prompt(JSON.stringify(panel.sync_project));
    try {
      await navigator.clipboard.writeText(request);
      button.textContent = t().instruction_sync_copied;
    } catch(e) {
      window.prompt(t().instruction_sync_copy, request);
    }
  };
  container.appendChild(button);
}

function openSkillSetup(project, group, name, action){
  if(currentProjectDir !== project || (selectedProject && selectedProject !== project)) return;
  setupTarget = {project, group, name, action, focused: false};
  setupSharingOpen.add(project);
  if(action.kind === 'compare') setupSharingOpen.add(JSON.stringify([project, name]));
  selectTab('Skills (who can see them)');
  rerender();
}

function setupActionButton(project, group, name, action){
  const button = document.createElement('button'); button.className = 'btn';
  button.textContent = t()[action.kind === 'compare' ? 'group_compare_sources' : 'group_share_claude'];
  button.ariaLabel = `${button.textContent} ${name}`;
  button.onclick = () => openSkillSetup(project, group, name, action);
  return button;
}

function panelSub(summary, text){
  const sub = document.createElement('span'); sub.className = 'panel-sub'; sub.textContent = ' · ' + text; summary.appendChild(sub);
}
function renderSharingSetup(container, panel, instructions, groups){
  if(!instructions?.sync_project || (selectedProject && selectedProject !== panel.project_dir)) return;
  const details = document.createElement('details'); details.className = 'setup-tools';
  details.open = setupSharingOpen.has(panel.project_dir);
  details.ontoggle = () => {
    if(details.open) setupSharingOpen.add(panel.project_dir);
    else setupSharingOpen.delete(panel.project_dir);
  };
  const summary = document.createElement('summary'); summary.textContent = t().setup_share;
  panelSub(summary, t().setup_share_sub);
  details.appendChild(summary);
  const toolbar = document.createElement('div'); toolbar.className = 'panel-actions';
  const rules = document.createElement('button'); rules.className = 'btn'; rules.textContent = t().setup_rules;
  rules.onclick = () => { selectTab('Instructions & agents (read-only)'); rerender(); };
  toolbar.appendChild(rules);
  renderInstructionSync(toolbar, instructions);
  details.appendChild(toolbar);

  const byFolder = new Map();
  for(const skill of panel.rows.flatMap(row => row.skills)){
    const variants = byFolder.get(skill.folder) || new Map();
    if(!variants.has(skill.real_source) || skill.linkable) variants.set(skill.real_source, skill);
    byFolder.set(skill.folder, variants);
  }
  const projectSkills = panel.project_skill_options || {};
  for(const [folder, originals] of Object.entries(projectSkills)){
    const variants = byFolder.get(folder) || new Map();
    for(const original of originals){
      if(!variants.has(original.source)) variants.set(original.source, {name: folder, real_source: original.source});
    }
    byFolder.set(folder, variants);
  }
  let target = setupTarget?.project === panel.project_dir ? setupTarget : null;
  if(target?.action.kind === 'compare'){
    const fresh = (groups || []).find(group => group.name === target.group)?.setup_actions?.[target.name];
    if(fresh?.kind === 'compare' && fresh.source === target.action.source) target.action = fresh;
    else setupTarget = target = null;
  }
  if(target?.action.kind === 'compare'){
    const variants = byFolder.get(target.name) || new Map();
    for(const source of [target.action.source, ...target.action.alternatives]){
      if(!variants.has(source)) variants.set(source, {name: target.name, real_source: source});
    }
    byFolder.set(target.name, variants);
  }
  const list = document.createElement('div'); list.className = 'setup-skills';
  for(const [folder, variants] of byFolder){
    const entries = [...variants.values()];
    if(entries.length < 2 && !entries[0].linkable && !(folder in projectSkills)) continue;
    const line = document.createElement('div'); line.className = 'row';
    let focus = line;
    const skill = entries[0];
    if(entries.length > 1){
      const sources = document.createElement('details');
      const key = JSON.stringify([panel.project_dir, folder]);
      sources.open = setupSharingOpen.has(key);
      sources.ontoggle = () => {
        if(sources.open) setupSharingOpen.add(key);
        else setupSharingOpen.delete(key);
      };
      const heading = document.createElement('summary');
      heading.textContent = `${folder} · ${t().setup_sources}`;
      sources.appendChild(heading);
      focus = heading;
      for(const source of entries){
        const path = document.createElement('div'); path.className = 'setup-skill-path';
        path.textContent = source.real_source;
        sources.appendChild(path);
      }
      line.appendChild(sources);
    } else {
      const name = document.createElement('span'); name.textContent = skill.name;
      name.title = skill.real_source;
      line.appendChild(name);
      const states = Object.values(skill.share_states || {});
      const ready = states.length && states.every(s => ['linked', 'original'].includes(s));
      const blocked = !skill.linkable || skill.share_source !== skill.real_source || states.some(s => !['missing','linked','original'].includes(s));
      if(!blocked && !ready){
        const button = document.createElement('button'); button.className = 'btn';
        button.textContent = t().share_short;
        button.ariaLabel = `${t().share_short} ${skill.name}`;
        button.onclick = () => {
          if(currentProjectDir === panel.project_dir && (!selectedProject || selectedProject === panel.project_dir)){
            linkSkill(skill.id, true, button, skill.share_source);
          }
        };
        line.appendChild(button);
        focus = button;
      } else {
        const status = document.createElement('span'); status.className = 'tag';
        status.textContent = blocked ? t().setup_unlinked : t().share_done;
        line.appendChild(status);
      }
    }
    if(target?.name === folder && variants.has(target.action.source)){
      if(target.action.kind === 'enable_claude' && !panel.link_dirs.some(dir => dir.dir === '.claude/skills' && dir.on)){
        const settings = document.createElement('button'); settings.className = 'btn';
        settings.textContent = t().group_claude_settings;
        settings.onclick = () => container.querySelector('[data-skill-link=".claude/skills"]')?.focus();
        line.appendChild(settings);
        focus = settings;
      }
      list.prepend(line);
      if(!target.focused){
        if(focus === line) line.tabIndex = -1;
        requestAnimationFrame(() => {
          if(focus.isConnected && setupTarget === target){
            target.focused = true;
            focus.focus();
          }
        });
      }
    } else list.appendChild(line);
  }
  if(!list.childElementCount) list.textContent = t().setup_empty;
  details.appendChild(list);
  container.appendChild(details);
}

function renderSetupSave(container, panel, instructions){
  if(!instructions?.sync_project || (selectedProject && selectedProject !== panel.project_dir)) return;
  const actions = document.createElement('div'); actions.className = 'panel-actions';
  const open = document.createElement('button'); open.className = 'btn toolbar-end';
  open.textContent = t().group_snapshot;
  actions.appendChild(open);
  container.appendChild(actions);
  open.onclick = () => {
    if(container.querySelector('.setup-form')) return;
    const form = document.createElement('form'); form.className = 'setup-form';
    const name = document.createElement('input'); name.type = 'text'; name.required = true;
    const body = document.createElement('textarea'); body.rows = 3;
    const include = document.createElement('input'); include.type = 'checkbox'; include.checked = true;
    const onboardingSnapshot = saveCurrentSwitchesRequest === panel.project_dir;
    if(onboardingSnapshot){ include.checked = true; include.disabled = true; saveCurrentSwitchesRequest = ''; }
    for(const [field, title] of [[name, t().setup_name], [body, t().setup_instructions], [include, t().setup_include_global]]){
      const label = document.createElement('label'); label.textContent = title;
      label.appendChild(field); form.appendChild(label);
    }
    const skills = document.createElement('fieldset');
    const legend = document.createElement('legend'); legend.textContent = t().setup_select_skills;
    skills.appendChild(legend);
    const choices = [];
    for(const [skill, variants] of Object.entries(panel.project_skill_options || {})){
      const label = document.createElement('label'); label.className = 'setup-choice';
      const pick = document.createElement('input'); pick.type = 'checkbox'; pick.value = skill;
      pick.disabled = variants.length !== 1;
      label.title = variants.map(v => v.source).join('\n');
      label.append(pick, document.createTextNode(' ' + skill));
      if(pick.disabled) label.appendChild(document.createTextNode(' · ' + t().setup_sources));
      else choices.push({pick, source: variants[0].source});
      skills.appendChild(label);
    }
    const summary = document.createElement('p'); summary.className = 'setup-snapshot-summary';
    form.appendChild(summary);
    const updateSummary = () => {
      skills.disabled = include.checked;
      const names = include.checked ? (panel.snapshot_current_skills || []) : choices.filter(({pick}) => pick.checked).map(({pick}) => pick.value);
      summary.textContent = t().snapshot_skill_count(names.length) + (names.length ? ' · ' + names.join(', ') : ' · ' + t().snapshot_empty_warning);
    };
    include.onchange = updateSummary;
    for(const choice of choices) choice.pick.onchange = updateSummary;
    updateSummary();
    const save = document.createElement('button'); save.className = 'btn'; save.type = 'submit'; save.textContent = t().group_snapshot;
    const cancel = document.createElement('button'); cancel.className = 'btn'; cancel.type = 'button'; cancel.textContent = t().group_cancel_instructions;
    cancel.onclick = () => form.remove();
    const buttons = document.createElement('div'); buttons.className = 'panel-actions'; buttons.append(save, cancel);
    form.appendChild(buttons);
    // 긴 프로젝트 스킬 목록을 내리지 않아도 저장 단추를 볼 수 있다.
    form.appendChild(skills);
    form.onsubmit = async e => {
      e.preventDefault();
      const group = name.value.trim();
      if(!group || (selectedProject && selectedProject !== panel.project_dir)) return;
      save.disabled = true;
      polling = false;
      try {
        const request = {action: 'snapshot', group, project: panel.project_dir, instructions: body.value,
          project_only: !include.checked, ...(onboardingSnapshot ? {require_members: true} : {})};
        if(request.project_only) request.selected_skills = Object.fromEntries(choices.filter(({pick}) => pick.checked).map(({pick, source}) => [pick.value, source]));
        const result = await postJSON('/api/group', request);
        if(!result.ok) alert(t().group_update_failed + (result.error || t().error));
        else {
          savedSetup = {project: panel.project_dir, group};
          form.remove();
          selectTab('Groups');
        }
      } catch(error){ alert(t().group_update_failed + error); }
      save.disabled = false;
      polling = true;
      await tick();
    };
    actions.after(form);
    form.scrollIntoView?.({block: 'start'});
    name.focus({preventScroll: true});
  };
  // 그룹 탭의 저장 단추가 이 탭으로 보냈으면 폼을 바로 연다(그린 뒤에 열어야 입력 칸에 포커스가 간다).
  if(saveFormRequest === panel.project_dir){ saveFormRequest = ''; setTimeout(() => open.onclick(), 0); }
}

function renderGroupOutcome(container, group, project){
  const outcome = group.disk_outcome;
  if(!outcome) return;
  const status = group.status || {};
  // 디스크 상태 한 줄: 에이전트별 구성원 x/y와 지침 상태, 누락, 단추
  const strip = document.createElement('div'); strip.className = 'gc-disk';
  const label = document.createElement('b'); label.textContent = t().disk_outcome; strip.appendChild(label);
  const displayedActions = new Set();
  const missingBy = [];
  for(const [agent, check] of Object.entries(outcome)){
    const bad = check.missing.length || check.needs_dir?.length || check.instructions === false;
    const el = agentDot(agent, bad ? ' no' : '');
    el.appendChild(document.createTextNode(` ${check.skills_found ?? check.found}/${check.skills_expected ?? check.expected}`));
    if(check.instructions !== null) el.appendChild(document.createTextNode(` · ${t().setup_rules} ${t()[check.instructions ? 'disk_instructions_ok' : 'disk_instructions_missing']}`));
    strip.appendChild(el);
    if(check.needs_dir?.length){
      const cmd = document.createElement('span'); cmd.className = 'gc-miss';
      cmd.textContent = `${shortAgent(agent)} ${t().group_state_cmd} · ${check.needs_dir.join(', ')}`;
      missingBy.push(cmd);
    }
    if(check.missing.length){
      const missing = document.createElement('span'); missing.className = 'gc-miss';
      missing.textContent = `${shortAgent(agent)} ${t().disk_missing} · ${check.missing.join(', ')}`;
      missingBy.push(missing);
      for(const skill of check.missing){
        const action = group.setup_actions?.[skill];
        const claude = agent === 'Claude Code' && status.definition !== 'stale';
        if(displayedActions.has(skill) || !action || (action.kind !== 'compare' && !claude)) continue;
        missingBy.push(setupActionButton(project, group.name, skill, action));
        displayedActions.add(skill);
      }
    }
  }
  for(const el of missingBy) strip.appendChild(el);
  const remaining = Object.entries(group.still_visible || {}).filter(([, names]) => names.length);
  if(remaining.length){
    const note = document.createElement('span'); note.className = 'gc-miss';
    note.textContent = `${t().disk_remaining}: ${remaining.map(([agent, names]) => `${shortAgent(agent)} (${names.join(', ')})`).join(' · ')}`;
    strip.appendChild(note);
  }
  const commands = Object.entries(group.cells || {}).filter(([, cells]) => cells.exclude === 'cmd').map(([agent]) => shortAgent(agent));
  if(commands.length){
    const note = document.createElement('span'); note.className = 'gc-miss'; note.textContent = `${t().group_state_cmd}: ${commands.join(', ')}`; strip.appendChild(note);
  }
  const button = (text, onclick) => {
    const b = document.createElement('button'); b.type = 'button'; b.className = 'gc-b gc-bs'; b.textContent = text;
    b.onclick = onclick; strip.appendChild(b); return b;
  };
  const reapply = button(t().group_reapply, () => {
    if(currentProjectDir !== project || (selectedProject && selectedProject !== project)) return;
    assignSet(group.name, reapply, undefined, undefined, groupConfirm(group, project));
  });
  // 확인 요청문은 Codex 와 Claude Code 만 다룬다. 다른 에이전트(agy 의 실행 명령 필요, AGENTS.override.md 의 지침)가 막지 않는다.
  const matches = ['Claude Code', 'Codex'].every(a => !outcome[a] || (!outcome[a].missing.length && outcome[a].instructions !== false));
  if(matches && status.definition === 'current' && status.last_apply === 'completed'
      && !['pending', 'conflict'].includes(status.instructions)){
    const verify = button(t().disk_verify_copy, async () => {
      if(currentProjectDir !== project || (selectedProject && selectedProject !== project)) return;
      const prompt = t().disk_verify_prompt(JSON.stringify(project), JSON.stringify(group.name));
      try { await navigator.clipboard.writeText(prompt); verify.textContent = t().instruction_sync_copied; }
      catch(error){ window.prompt(t().disk_verify_copy, prompt); }
    });
  }
  if(group.codex_command){
    const copy = button(t().group_codex_copy, async () => {
      try{ await navigator.clipboard.writeText(group.codex_command); copy.textContent = t().group_codex_copied; }
      catch(e){ window.prompt('', group.codex_command); }
    });
    copy.title = `${t().group_tip_codex_cmd}\n${group.codex_command}`;
    const help = document.createElement('span'); help.textContent = t().group_codex_run_help; strip.appendChild(help);
  }
  if(group.agy_command){
    const copy = button(t().group_agy_copy, async () => {
      try{ await navigator.clipboard.writeText(group.agy_command); copy.textContent = t().group_codex_copied; }
      catch(e){ window.prompt('', group.agy_command); }
    });
    copy.title = `${t().group_tip_agy_cmd}\n${group.agy_command}`;
  }
  container.appendChild(strip);
}

