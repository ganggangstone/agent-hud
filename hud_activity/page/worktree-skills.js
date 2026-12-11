function wtState(state){ return t()['wt_' + state] || state; }
const WT_WARN = ['conflict', 'broken', 'occupied', 'blocked', 'source_missing'];
// 폴더별 상태 개수: ".agents/skills: 연결됨 2, 없음 1 · .claude/skills: ..."
function wtSummary(skills){
  const by = {};
  for(const s of skills){ const d = by[s.dir] ||= {}; d[s.state] = (d[s.state] || 0) + 1; }
  return Object.entries(by).map(([dir, c]) =>
    dir + ': ' + Object.entries(c).map(([st, n]) => wtState(st) + ' ' + n).join(', ')).join(' · ');
}
// 스킬 한 행, 대상 폴더별 상태 열. 펼침 여부는 프로젝트+워크트리별로 폴링 재렌더 뒤에도 유지한다.
function wtDetail(row, project){
  const key = project + '\n' + row.path;
  const d = document.createElement('details'); d.className = 'wt-detail';
  d.open = !!worktreeRowOpen[key]; d.ontoggle = () => { worktreeRowOpen[key] = d.open; };
  const s = document.createElement('summary'); s.textContent = t().wt_detail; d.appendChild(s);
  const dirs = [...new Set(row.skills.map(x=>x.dir))];
  const table = document.createElement('table'); table.style.cssText = 'border-collapse:collapse;margin:4px 0';
  const tr = (cells, head) => {
    const r = document.createElement('tr');
    for(const c of cells){
      const td = document.createElement(head ? 'th' : 'td'); td.textContent = c; td.style.cssText = 'padding:2px 10px 2px 0';
      if(head){ td.scope = 'col'; td.style.textAlign = 'left'; }
      r.appendChild(td);
    }
    table.appendChild(r);
  };
  tr([t().wt_skill_col, ...dirs], true);
  for(const name of [...new Set(row.skills.map(x=>x.name))]){
    tr([name, ...dirs.map(dir => { const x = row.skills.find(k=>k.name === name && k.dir === dir); return x ? wtState(x.state) : '-'; })]);
  }
  d.appendChild(table);
  return d;
}
function worktreeRequest(action, project, extra){
  return postJSON('/api/worktrees', {action, project, ...extra});
}
function renderWorktrees(container, w, project){
  if(!w) return;
  const wrap = document.createElement('details'); wrap.className = 'wt-panel';
  wrap.open = worktreeOpen;
  wrap.ontoggle = () => { worktreeOpen = wrap.open; };
  const summary = document.createElement('summary'); summary.textContent = t().wt_title;
  const others = (w.rows || []).filter(r => r.path !== project).length;
  if(others) panelSub(summary, t().wt_sub(others));
  wrap.appendChild(summary);
  const note = (text) => { const n = document.createElement('div'); n.className = 'note'; n.textContent = text; wrap.appendChild(n); return n; };
  if(w.query_failed){ note(t().wt_query_failed); container.appendChild(wrap); return; }
  if(!w.can_apply) note(t().wt_root_only);
  const draft = worktreeDrafts[project] ||= {
    skills: w.config ? w.config.skills.map(s=>({...s})) : w.skills.filter(s=>s.selected).map(s=>({name:s.name,source:s.source})),
    dirs: w.config ? [...w.config.dirs] : ['.agents/skills', '.claude/skills'], targets: [], preview: null, srcOpen: {}
  };
  const config = () => ({skills: draft.skills, dirs: draft.dirs});
  const claudeImpact = () => draft.dirs.includes('.claude/skills') ? '\n\n' + t().wt_claude_impact : '';
  const invalidate = () => { draft.preview = null; output.textContent = t().wt_preview_needed; apply.disabled = true; };
  const skillTitle = document.createElement('div'); skillTitle.textContent = t().wt_skills; skillTitle.style.marginTop = '12px'; wrap.appendChild(skillTitle);
  const skills = document.createElement('div'); skills.style.cssText = 'max-height:170px;overflow:auto;margin:6px 0';
  // Include pinned defaults whose installation is no longer in the source index.
  const choices = [...w.skills];
  for(const selected of draft.skills){
    if(!choices.some(s=>s.name === selected.name && s.source === selected.source)) choices.push(selected);
  }
  // One row per name. Same names from different sources stay a single explicit choice via the select.
  const sourcesByName = new Map();
  for(const sk of choices){
    if(!sourcesByName.has(sk.name)) sourcesByName.set(sk.name, []);
    sourcesByName.get(sk.name).push(sk.source);
  }
  for(const [name, sources] of sourcesByName){
    const item = document.createElement('div'); item.className = 'wt-skill'; item.dataset.name = name; item.style.cssText = 'font-size:12px;padding:2px 0';
    const pinned = draft.skills.find(s=>s.name === name);
    let source = pinned ? pinned.source : sources[0];
    const label = document.createElement('label');
    const cb = document.createElement('input'); cb.type = 'checkbox'; cb.disabled = !w.can_apply; cb.checked = !!pinned;
    cb.onchange = () => {
      draft.skills = draft.skills.filter(s=>s.name !== name);
      if(cb.checked) draft.skills.push({name,source});
      invalidate();
    };
    label.appendChild(cb); label.appendChild(document.createTextNode(' ' + name)); item.appendChild(label);
    if(sources.length > 1){
      const pick = document.createElement('select'); pick.style.cssText = 'margin-left:8px;max-width:60%'; pick.disabled = !w.can_apply;
      for(const s of sources){ const op = document.createElement('option'); op.value = s; op.textContent = s; pick.appendChild(op); }
      pick.value = source;
      pick.onchange = () => {
        source = pick.value;
        if(cb.checked){ draft.skills = draft.skills.map(s=>s.name === name ? {name,source} : s); invalidate(); }
      };
      item.appendChild(pick);
    }
    const more = document.createElement('details'); more.style.cssText = 'margin-left:20px';
    more.open = !!draft.srcOpen[name]; more.ontoggle = () => { draft.srcOpen[name] = more.open; };
    const ms = document.createElement('summary'); ms.textContent = t().wt_source_detail; more.appendChild(ms);
    for(const s of sources){ const p = document.createElement('div'); p.className = 'dim'; p.textContent = s; more.appendChild(p); }
    item.appendChild(more); skills.appendChild(item);
  }
  wrap.appendChild(skills);
  for(const dir of ['.agents/skills','.claude/skills']){
    const label = document.createElement('label'); label.style.marginRight = '12px';
    const cb = document.createElement('input'); cb.type = 'checkbox'; cb.checked = draft.dirs.includes(dir); cb.disabled = !w.can_apply;
    cb.onchange = () => { draft.dirs = draft.dirs.filter(d=>d !== dir); if(cb.checked) draft.dirs.push(dir); invalidate(); };
    label.appendChild(cb); label.appendChild(document.createTextNode(' '+dir)); wrap.appendChild(label);
  }
  const targetTitle = document.createElement('h3'); targetTitle.className = 'section-label'; targetTitle.textContent = t().wt_targets;
  wrap.appendChild(targetTitle);
  for(const row of w.rows){
    const line = document.createElement('div'); line.className = 'wt-row'; line.style.cssText = 'padding:8px 0;border-top:1px solid var(--border);font-size:12px;overflow-wrap:anywhere';
    const label = document.createElement('label'); const cb = document.createElement('input'); cb.type = 'checkbox';
    cb.disabled = !w.can_apply || !row.available; cb.checked = draft.targets.includes(row.path);
    cb.onchange = () => { draft.targets = draft.targets.filter(p=>p !== row.path); if(cb.checked) draft.targets.push(row.path); invalidate(); };
    label.appendChild(cb); label.appendChild(document.createTextNode(' '+row.path+' · '+(row.branch || t().wt_detached)));
    line.appendChild(label);
    const mode = document.createElement('select'); mode.style.marginLeft = '8px'; mode.disabled = !w.can_apply || !row.available;
    for(const value of ['inherit','exclude','custom']){
      const op = document.createElement('option'); op.value=value; op.textContent=t()['wt_'+value]; mode.appendChild(op);
    }
    mode.value = row.mode;
    mode.onchange = async () => {
      const selected = mode.value;
      if(!confirm(t().wt_override_confirm + (selected === 'custom' ? claudeImpact() : ''))){ mode.value = row.mode; return; }
      try{
        const r = await worktreeRequest('override', project, {target:row.path,mode:selected,config:config()});
        if(!r.ok) alert(r.error || t().error);
        await rerender();
      } catch(e){ alert(t().error+e); mode.value=row.mode; }
    };
    line.appendChild(mode);
    const state = document.createElement('div'); state.className = 'dim';
    state.textContent = row.available ? '' : t().wt_unavailable;
    if(row.skills.length) state.textContent += (state.textContent ? ' · ' : '') + wtSummary(row.skills);
    if(row.result){ state.textContent += ' · '+t().wt_applied_at(row.result.at); if(row.result.error) state.textContent += ' · '+row.result.error; }
    line.appendChild(state);
    // Children are appended after the text is final: a later textContent write would wipe them.
    const warns = row.skills.filter(s=>WT_WARN.includes(s.state));
    if(warns.length){
      const warn = document.createElement('div'); warn.className = 'wt-warn'; warn.style.color = 'var(--danger, #e5534b)';
      warn.textContent = warns.map(s=>s.name+' ('+s.dir+'): '+wtState(s.state)).join(', ');
      line.appendChild(warn);
    }
    if(row.skills.length) line.appendChild(wtDetail(row, project));
    wrap.appendChild(line);
  }
  const actions = document.createElement('div'); actions.style.cssText = 'display:flex;gap:8px;flex-wrap:wrap;margin:8px 0'; wrap.appendChild(actions);
  const button = text => { const b = document.createElement('button'); b.textContent=text; b.className='card-action'; actions.appendChild(b); return b; };
  const preview = button(t().wt_preview); preview.disabled = !w.can_apply;
  const apply = button(t().wt_apply); apply.disabled = !w.can_apply || !draft.preview;
  const save = button(t().wt_auto_on); save.disabled = !w.can_apply;
  if(w.enabled) save.className += ' btn-on';
  const off = button(t().wt_auto_off); off.disabled = !w.can_apply || !w.enabled;
  const output = document.createElement('pre'); output.style.cssText = 'white-space:pre-wrap;font:12px/1.5 inherit;overflow-wrap:anywhere'; wrap.appendChild(output);
  function showResult(result){
    const lines = (result.rows||[]).map(r=>r.project+'/'+r.dir+'/'+r.name+' → '+r.source+' · '+wtState(r.state));
    if(result.error) lines.unshift(result.error);
    output.textContent = lines.join('\n') || t().wt_saved;
  }
  if(draft.preview) showResult(draft.preview); else output.textContent = t().wt_preview_needed;
  preview.onclick = async () => {
    try{
      if(!draft.skills.length || !draft.dirs.length || !draft.targets.length){ alert(t().wt_choose); return; }
      draft.preview = await worktreeRequest('preview', project, {targets:draft.targets,config:config()});
      showResult(draft.preview); apply.disabled = !draft.preview.ok;
    } catch(e){ invalidate(); alert(t().error+e); }
  };
  apply.onclick = async () => {
    if(!draft.preview || !confirm(t().wt_confirm + claudeImpact())) return;
    apply.disabled = true;
    try{
      draft.preview = await worktreeRequest('apply', project, {targets:draft.targets,config:config()});
      showResult(draft.preview);
    } catch(e){ invalidate(); alert(t().error+e); }
  };
  save.onclick = async () => {
    if(!confirm(t().wt_auto_confirm + claudeImpact())) return;
    try{
      const r = await worktreeRequest('policy', project, {enabled:true,config:config()});
      if(!r.ok) alert(r.error || t().error); else await rerender();
    } catch(e){ alert(t().error+e); }
  };
  off.onclick = async () => {
    try{
      const r = await worktreeRequest('policy', project, {enabled:false});
      if(!r.ok) alert(r.error || t().error); else await rerender();
    } catch(e){ alert(t().error+e); }
  };
  container.appendChild(wrap);
}

