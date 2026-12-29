// ---- 스킬 탭 (#52): 고정 열 표 ----
let skillFilter = 'all';
const SKILL_CHIPS = ['all', 'on', 'manual', 'off', 'codex'];
// 스킬 하나가 지금 어느 칸(칩)에 드는지. null이면 이 화면에서 바꿀 수 없는 스킬이라 "전체"에만 센다.
// name-only는 이름 칠 때만 쪽에 센다(둘 다 설명을 통째로 싣지 않는다).
function skillStateOf(row, s){
  if(s.fixed) return 'codex';
  if(row.enabled !== null) return !row.enabled ? 'off' : s.manual_only ? 'manual' : 'on';
  if(s.enabled === undefined) return null;
  const st = skillSwitch(s).st;
  return st === 'name_only' ? 'manual' : st;
}
function agentDot(a, cls, title){
  const el = document.createElement('span'); el.className = 'skt-a' + cls;
  el.appendChild(document.createElement('i'));
  el.appendChild(document.createTextNode(shortAgent(a)));
  if(title) el.title = title;
  return el;
}
// 세그먼트 컨트롤. 누르면 그 값으로 바로 정한다(돌려 가며 바꾸지 않는다).
function segControl(options, current, pick){
  const seg = document.createElement('div'); seg.className = 'skt-seg';
  for(const o of options){
    const b = document.createElement('button');
    b.className = o.key === current ? ('is-on ' + (o.cls || '')).trim() : '';
    b.textContent = o.label; b.ariaPressed = String(o.key === current);
    if(o.title) b.title = o.title;
    b.disabled = !!o.disabled;
    b.onclick = e => { e.stopPropagation(); if(o.key !== current) pick(o.key, b); };
    seg.appendChild(b);
  }
  return seg;
}
function shareSwitch(on, title, label, pick){
  const b = document.createElement('button');
  b.className = 'skt-sw' + (on ? ' is-on' : '');
  b.role = 'switch'; b.ariaChecked = String(on); b.ariaLabel = label;
  if(title) b.title = title;
  b.onclick = e => { e.stopPropagation(); pick(b); };
  return b;
}
// CSS만으로 열리는 ? 말풍선. 마우스를 올리거나 키보드로 포커스하면 보인다.
function tipMark(text, right){
  const q = document.createElement('span'); q.className = 'tipq' + (right ? ' r' : ''); q.tabIndex = 0;
  q.appendChild(document.createTextNode('?'));
  const b = document.createElement('span'); b.className = 'tipb'; b.role = 'tooltip'; b.textContent = text;
  q.appendChild(b); return q;
}
function sktRow(tbody, cls){
  const tr = document.createElement('tr'); if(cls) tr.className = cls;
  tbody.appendChild(tr); return tr;
}
function sktCell(tr, cls){
  const td = document.createElement('td'); if(cls) td.className = cls;
  tr.appendChild(td); return td;
}
function sktFullRow(tbody, node){
  const tr = sktRow(tbody, ''); const td = sktCell(tr, ''); td.colSpan = 5; td.appendChild(node); return tr;
}
// 설명 한 줄. 잘렸으면 「전체 보기」로 아래에 전체 글을 연다(열려 있는 동안 갱신을 멈춘다).
function skillSubLine(tbody, text, full){
  const sub = document.createElement('div'); sub.className = 'skt-sub skt-desc'; sub.title = full;
  const line = document.createElement('span'); line.textContent = text; sub.appendChild(line);
  if(full && (full.length > 60 || text !== full)){
    const more = document.createElement('span'); more.className = 'skt-more clickable'; more.textContent = t().read_full_short;
    more.title = t().read_full_tip;
    const dbox = document.createElement('div'); dbox.className = 'content'; dbox.textContent = full;
    const dtr = sktFullRow(tbody, dbox); dtr.hidden = true;
    more.onclick = e => {
      e.stopPropagation();
      const opening = !dbox.classList.contains('open');
      dbox.classList.toggle('open'); dtr.hidden = !opening;
      if(opening) pausePolling(dbox); else resumePolling(dbox);
      if(!opening) tick();
    };
    sub.appendChild(more);
  }
  return sub;
}
function skillRowTable(tbody, p, row, s, indent){
  const isPlugin = row.enabled !== null;
  const agents = p.agents || [];
  const tr = sktRow(tbody, '');
  const nameTd = sktCell(tr, indent ? 'skt-indent' : '');
  const name = document.createElement('div'); name.className = 'skt-name' + (indent ? ' skt-child' : '');
  name.textContent = s.name;
  const ttag = tokTag(s, p.tokens);
  if(ttag) name.appendChild(ttag);
  if((s.issues||[]).length){
    // 명세 위반이지 로드 실패가 아니다. 표현을 그렇게 유지할 것.
    const w = document.createElement('span'); w.className = 'warn';
    w.textContent = t().spec_issue;
    w.title = s.issues.map(i => (t().issue[i.code] || (x=>i.code))(i)).join('\n');
    name.appendChild(w);
  }
  nameTd.appendChild(name);
  const full = s.desc || '';
  const plugin = s.fixed ? ((s.roots||[])[0] || '').replace(/^Codex plugin /, '') : '';
  nameTd.appendChild(skillSubLine(tbody, s.fixed ? t().fixed_codex_sub(plugin) : full, full));
  sktCell(tr, 'skt-tok');
  const agTd = sktCell(tr, ''); const ag = document.createElement('div'); ag.className = 'skt-ag';
  for(const a of agents){
    // 스위치로 끈 스킬은 Claude Code가 읽지 않는다. 폴더를 볼 수 있어도 꺼진 것으로 그린다.
    const on = (s.agents||[]).includes(a) && !(a === 'Claude Code' && s.enabled === false);
    ag.appendChild(agentDot(a, on ? '' : ' no', on ? t().badge_on_tip(a) : t().badge_off_tip(a)));
  }
  agTd.appendChild(ag);
  const stateTd = sktCell(tr, '');
  const fixedHelp = fixedSkillHelp(stateTd, s);
  if(!fixedHelp && !isPlugin && s.enabled !== undefined){
    // 플러그인 밖 스킬만 상태 컨트롤이 있다. 플러그인 스킬은 플러그인째 켜고 끈다.
    const st = skillSwitch(s).st;
    const tip = s.manual_only && st === 'manual' ? t().skill_manual_md_tip
      : { on: t().skill_on_tip, name_only: t().skill_name_only_tip, manual: t().skill_manual_tip, off: t().skill_off_tip }[st];
    const opts = [
      {key: 'on', label: t().on, disabled: !!s.manual_only, title: st === 'on' ? tip : (s.manual_only ? t().skill_manual_md_tip : '')},
      {key: 'manual', label: t().manual, cls: 'm', title: st === 'manual' ? tip : ''},
      {key: 'off', label: t().off, cls: 'x', title: st === 'off' ? tip : ''}];
    if(st === 'name_only') opts.push({key: 'name_only', label: t().name_only, cls: 'x', title: tip});
    const value = {on: 'on', manual: 'user-invocable-only', off: 'off'};
    stateTd.appendChild(segControl(opts, st, (k, b) => toggleSkill(s.folder || s.name, value[k], b)));
  }
  const shareTd = sktCell(tr, '');
  if(s.linkable){
    // 섹션과 같은 말이면 글자를 반복하지 않는다. 뱃지와 같은 규칙.
    const miss = (s.missing||[]).map(shortAgent);
    shareTd.appendChild(shareSwitch(!!s.shared, miss.length ? t().share_to(miss) : t().share_done,
      t().share_short + ' ' + s.name, b => linkSkill(s.id, !s.shared, b)));
  }
  if(fixedHelp) sktFullRow(tbody, fixedHelp).className = 'skt-help';
}
function pluginRowTable(tbody, p, row, shown){
  const agents = p.agents || [];
  const key = row.name;
  const skills = row.skills || [];
  const hasSkills = skills.length > 0;
  const st = row.section_state || {};
  const tr = sktRow(tbody, hasSkills ? 'clickable' : '');
  const nameTd = sktCell(tr, '');
  const name = document.createElement('div'); name.className = 'skt-name';
  const label = document.createElement('span');
  label.textContent = (hasSkills ? (skillsOpen[key] ? '▾ ' : '▸ ') : '') + row.name;
  label.title = row.source ? t().from + row.source : '';
  name.appendChild(label);
  for(const g of (row.modes||[])){
    const gtag = document.createElement('span'); gtag.className = 'skt-gtag clickable'; gtag.textContent = t().grp_tag(g);
    gtag.onclick = e => { e.stopPropagation(); selectTab('Groups'); rerender(); };
    name.appendChild(gtag);
  }
  nameTd.appendChild(name);
  // 버전 · 스킬 수 · 함께 든 구성요소. 구성요소 표시는 체크(공유 스위치)가 스킬만 옮긴다는 걸 알려 준다.
  const sub = document.createElement('div'); sub.className = 'skt-sub';
  const parts = [];
  parts.push(document.createTextNode('v' + row.version));
  if(hasSkills) parts.push(document.createTextNode(t().skills_count(skills.length)));
  for(const comp of (row.components||[])){
    const tag = document.createElement('span');
    tag.className = 'comp' + (comp.portable ? '' : ' stays');
    const cl = t().comp[comp.name] || comp.name;
    tag.textContent = t().comp_count(cl, comp.n || 1);
    tag.title = t().comp_tip(cl);
    parts.push(tag);
  }
  parts.forEach((n, i) => { if(i) sub.appendChild(document.createTextNode(' · ')); sub.appendChild(n); });
  nameTd.appendChild(sub);
  const tokTd = sktCell(tr, 'skt-tok');
  const nums = p.tokens && p.tokens.state === 'ok' ? skills.map(x => x.tokens).filter(n => typeof n === 'number') : [];
  tokTd.textContent = nums.length ? nums.reduce((a, b) => a + b, 0).toLocaleString() : '—';
  const agTd = sktCell(tr, ''); const ag = document.createElement('div'); ag.className = 'skt-ag';
  for(const a of agents){
    const v = st[a] || 'none';
    ag.appendChild(agentDot(a, v === 'all' ? '' : v === 'some' ? ' partial' : ' no',
      v === 'all' ? t().badge_on_tip(a) : v === 'some' ? t().partly(a) : t().badge_off_tip(a)));
  }
  agTd.appendChild(ag);
  const stateTd = sktCell(tr, '');
  stateTd.appendChild(segControl([
    {key: 'on', label: t().plugin_seg_on, title: row.enabled ? t().plugin_on_tip : ''},
    {key: 'off', label: t().plugin_seg_off, cls: 'x', title: row.enabled ? '' : t().plugin_off_tip}],
    row.enabled ? 'on' : 'off', (k, b) => toggle(row.name, k === 'on', b)));
  const shareTd = sktCell(tr, '');
  const ids = skills.filter(x => x.linkable).map(x => x.id);
  if(ids.length){
    const miss = agents.filter(a => (st[a] || 'none') !== 'all');
    shareTd.appendChild(shareSwitch(skills.every(x => x.shared), miss.length ? t().share_to(miss.map(shortAgent)) : t().share_done,
      t().share_short + ' ' + row.name, b => linkSkill(ids, !skills.every(x => x.shared), b)));
  }
  if(hasSkills) tr.onclick = e => { if(!e.target.closest('button,.skt-gtag')){ skillsOpen[key] = !skillsOpen[key]; rerender(); } };
  if(skillsOpen[key]){
    if(hasSkills) for(const s of shown) skillRowTable(tbody, p, row, s, true);
    else { const note = document.createElement('div'); note.className = 'note'; note.textContent = t().no_skills_found; sktFullRow(tbody, note); }
  }
}
function renderSkillsTab(c, p, d){
  c.className = 'skills-tab';
  const instructions = d.panels.find(panel => panel.files);
  const rows = p.rows || [];
  const counts = {all: 0, on: 0, manual: 0, off: 0, codex: 0};
  for(const row of rows) for(const s of row.skills || []){
    counts.all++;
    const k = skillStateOf(row, s); if(k) counts[k]++;
  }
  const keep = (row, s) => skillFilter === 'all' || skillStateOf(row, s) === skillFilter;

  // 머리 줄: 제목 + 개수·토큰 + 필터 칩
  const head = document.createElement('div'); head.className = 'skills-head';
  const h1 = document.createElement('h1'); h1.textContent = t().title_skills; head.appendChild(h1);
  renderTokens(head, p.tokens, p.agents);
  const chips = document.createElement('div'); chips.className = 'skt-chips';
  for(const k of SKILL_CHIPS){
    const chip = document.createElement('button'); chip.className = 'skt-chip' + (skillFilter === k ? ' is-on' : '');
    chip.textContent = (k === 'all' ? t().chip_all : k === 'codex' ? t().fixed_codex : t()[k]) + ' ';
    const n = document.createElement('b'); n.textContent = counts[k]; chip.appendChild(n);
    chip.onclick = () => { skillFilter = k; if(lastState) paintBody(lastState); };
    chips.appendChild(chip);
  }
  head.appendChild(chips);
  const legend = document.createElement('p'); legend.className = 'gc-note'; legend.textContent = t().skill_choice_explain; head.appendChild(legend);
  c.appendChild(head);

  // 접이식 패널 둘과 연결 폴더 줄
  const panels = document.createElement('div'); panels.className = 'skt-panels';
  renderSharingSetup(panels, p, instructions, d.panels.find(panel => panel.groups)?.groups);
  renderSetupSave(panels, p, instructions);
  renderWorktrees(panels, p.worktrees, p.project_dir);
  const opts = document.createElement('div'); opts.className = 'skt-opts';
  if(p.link_dirs){
    // 공유와 그룹이 어느 폴더에 링크를 만드는지. 쓰지 않는 에이전트의 폴더를 여기서 뺀다.
    const box = document.createElement('div'); box.className = 'link-options';
    box.title = t().link_dirs_tip;
    box.appendChild(document.createTextNode(t().link_dirs_label + ' '));
    for(const dir of p.link_dirs){
      const label = document.createElement('label'); label.className = 'lk-opt';
      const cb = document.createElement('input'); cb.type = 'checkbox'; cb.checked = dir.on;
      cb.dataset.skillLink = dir.dir;
      // 마지막 하나는 끌 수 없다. 공유할 곳이 없으면 체크박스가 아무 일도 못 한다.
      cb.disabled = dir.on && p.link_dirs.filter(x => x.on).length === 1;
      cb.onchange = () => {
        cb.blur();
        setLinkDirs(p.link_dirs.filter(x => x.dir === dir.dir ? cb.checked : x.on).map(x => x.dir));
      };
      label.appendChild(cb);
      label.title = dir.dir;
      label.appendChild(document.createTextNode(dir.dir));
      box.appendChild(label);
    }
    opts.appendChild(box);
  }
  if(p.claude_connect){
    // 설치 뒤에 빠진 링크. 저장소에 파일이 말없이 생기지 않도록 누를 때만 만든다.
    const cc = p.claude_connect;
    const box = document.createElement('div'); box.className = 'note skt-connect';
    const line = document.createElement('div');
    line.textContent = cc.group ? t().claude_connect_group(cc.group) : t().claude_connect(cc.names.length);
    box.appendChild(line);
    if(cc.names.length){
      const list = document.createElement('div');
      list.textContent = cc.names.slice(0, 5).join(', ') + (cc.names.length > 5 ? ' ' + t().group_more(cc.names.length - 5) : '');
      list.title = cc.names.join(', ');
      box.appendChild(list);
    }
    const actions = document.createElement('div'); actions.style.marginTop = '6px';
    const yes = document.createElement('button'); yes.className = 'btn'; yes.textContent = t().claude_connect_yes;
    yes.onclick = () => connectClaude(false);
    const no = document.createElement('button'); no.className = 'btn'; no.style.marginLeft = '8px'; no.textContent = t().claude_connect_no;
    no.title = t().claude_connect_no_tip;
    no.onclick = () => connectClaude(true);
    actions.appendChild(yes); actions.appendChild(no);
    box.appendChild(actions);
    opts.appendChild(box);
  }
  if(panels.children.length) c.appendChild(panels);
  if(opts.children.length) c.appendChild(opts);

  if(!rows.length){
    const e = document.createElement('div'); e.className = 'empty';
    e.innerHTML = `<span>📦</span><span>${t().no_skills}</span>`;
    c.appendChild(e);
    return;
  }

  // 표: 묶음 행(플러그인 · 개별 스킬 · Codex 플러그인 스킬) 아래에 행을 둔다.
  const box = document.createElement('div'); box.className = 'skt-wrap';
  const table = document.createElement('table'); table.className = 'skt';
  const thead = document.createElement('thead'); const htr = document.createElement('tr');
  for(const [i, text] of [t().col_name, t().col_tokens, t().col_agents, t().col_state, t().share_col].entries()){
    const th = document.createElement('th'); th.scope = 'col'; th.textContent = text;
    if(i === 4) th.appendChild(tipMark(t().share_col_tip, true));
    if(i === 1) th.className = 'skt-tok';
    htr.appendChild(th);
  }
  thead.appendChild(htr); table.appendChild(thead);
  const tbody = document.createElement('tbody');
  const group = (text, tip) => { const tr = sktRow(tbody, 'skt-grp'); const td = sktCell(tr, ''); td.colSpan = 5; td.textContent = text; if(tip) td.appendChild(tipMark(tip, false)); };
  const plugins = rows.filter(r => r.enabled !== null && (skillFilter === 'all' || (r.skills||[]).some(s => keep(r, s))));
  const loose = rows.find(r => r.enabled === null);
  const looseShown = loose ? (loose.skills||[]).filter(s => !s.fixed && keep(loose, s)) : [];
  const fixedShown = loose ? (loose.skills||[]).filter(s => s.fixed && keep(loose, s)) : [];
  if(plugins.length){
    group(t().grp_plugins(plugins.length));
    for(const row of plugins) pluginRowTable(tbody, p, row, (row.skills||[]).filter(s => keep(row, s)));
  }
  if(looseShown.length){
    group(t().grp_loose(looseShown.length));
    for(const s of looseShown) skillRowTable(tbody, p, loose, s, false);
  }
  if(fixedShown.length){
    group(t().grp_codex(fixedShown.length), t().fixed_codex_tip);
    for(const s of fixedShown) skillRowTable(tbody, p, loose, s, false);
  }
  table.appendChild(tbody); box.appendChild(table); c.appendChild(box);
}

