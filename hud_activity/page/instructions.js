// ---- 지침 탭 (#53): 파일 표 ----
// 필터는 저장하지 않는다. 펼침(관련 문서·만드는 방법)은 갱신 뒤에도 남는다.
let insFilter = 'all';
const insRelOpen = {};
const INS_CHIPS = ['all', 'global', 'project', 'none'];
const INS_MAIN = ['Claude Code', 'Codex', 'Cursor'];
const INS_REL_FOLD = 3;   // 관련 문서가 이보다 많으면 한 줄로 접는다
const insSize = n => n >= 1024 ? (n / 1024).toFixed(1) + 'KB' : n + 'B';
// 도구 이름표("Codex · Cursor · Zed +", "Codex (replaces AGENTS.md)")를 에이전트 이름 목록으로
const insTools = tool => (tool || '').replace(/ \(.*\)$/, '').replace(/ \+$/, '').split(' · ').filter(Boolean).map(shortAgent);
function insDot(cls, label, title){
  const el = document.createElement('span'); el.className = 'ins-st ' + cls;
  el.appendChild(document.createElement('i'));
  if(label) el.appendChild(document.createTextNode(label));
  if(title) el.title = title;
  return el;
}
function renderInstructionsTab(c, p){
  c.className = 'skills-tab';
  const files = p.files || [], agents = p.agents || [];
  const base = q => q.split('/').pop();
  const home = q => q.replace(/^\/Users\/[^/]+|^\/home\/[^/]+/, '~');
  const inProject = q => q.startsWith(p.project_dir + '/') ? q.slice(p.project_dir.length + 1) : home(q);   // 관련 문서는 프로젝트 안이면 상대 경로로
  // 같은 내용을 읽는 파일은 원본 아래에 들여 쓴다(가리키는 파일이 대상 아래로 간다).
  const byPath = new Map(files.map(f => [f.path, f]));
  const targetsOf = f => !f.link ? [] : f.link.kind === 'symlink' ? [f.link.target] : f.link.targets.map(x => x.path);
  const children = new Map();
  for(const f of files) for(const tp of targetsOf(f)) if(byPath.has(tp)) (children.get(tp) || children.set(tp, []).get(tp)).push(f);
  const nested = new Set([...children.values()].flat().map(f => f.path));
  // 읽는 에이전트: 파일 자신의 도구 + 이 파일을 가리키는 파일을 읽는 에이전트
  const readersOf = (f, seen = new Set()) => {
    if(seen.has(f.path)) return [];
    seen.add(f.path);
    const out = insTools(f.tool);
    for(const r of children.get(f.path) || []) for(const a of readersOf(r, seen)) if(!out.includes(a)) out.push(a);
    return out;
  };
  const counts = {all: files.length, global: 0, project: 0, none: 0};
  for(const f of files){ counts[f.scope]++; if(!f.exists) counts.none++; }

  const head = document.createElement('div'); head.className = 'skills-head';
  const h1 = document.createElement('h1'); h1.textContent = t().title_instructions;
  const sub = document.createElement('span'); sub.className = 'ins-sub'; sub.textContent = t().ins_sub;
  h1.appendChild(sub); head.appendChild(h1);
  const chips = document.createElement('div'); chips.className = 'skt-chips';
  for(const k of INS_CHIPS){
    const chip = document.createElement('button'); chip.className = 'skt-chip' + (insFilter === k ? ' is-on' : '');
    chip.textContent = (k === 'all' ? t().chip_all : k === 'global' ? t().scope_global : k === 'project' ? t().scope_project : t().ins_none) + ' ';
    const n = document.createElement('b'); n.textContent = counts[k]; chip.appendChild(n);
    chip.onclick = () => { insFilter = k; redraw(); };
    chips.appendChild(chip);
  }
  head.appendChild(chips);
  c.appendChild(head);
  const redraw = () => { polling = true; if(lastState) paintBody(lastState); };

  const tip = document.createElement('div'); tip.className = 'ins-tip';
  const label = document.createElement('b'); label.textContent = t().ins_order_label;
  const body = document.createElement('span'); body.className = 'ins-body'; body.textContent = t().ins_order;
  tip.append(label, body);
  if(p.truncated){
    const w = document.createElement('span'); w.className = 'ins-warn'; w.textContent = '⚠ ' + t().scan_truncated;
    tip.appendChild(w);
  }
  c.appendChild(tip);

  const box = document.createElement('div'); box.className = 'skt-wrap';
  const table = document.createElement('table'); table.className = 'skt ins';
  const thead = document.createElement('thead'); const htr = document.createElement('tr');
  for(const [i, text] of [t().ins_col_file, t().col_agents, t().col_state, t().ins_col_size, t().ins_col_mod, ''].entries()){
    const th = document.createElement('th'); th.scope = 'col'; th.textContent = text;
    if(i === 3 || i === 4) th.className = 'ins-r';
    htr.appendChild(th);
  }
  thead.appendChild(htr); table.appendChild(thead);
  const tbody = document.createElement('tbody');
  const COLS = 6;
  const group = (text, extra) => {
    const tr = sktRow(tbody, 'skt-grp'); const td = sktCell(tr, ''); td.colSpan = COLS; td.textContent = text;
    if(extra){ const s = document.createElement('span'); s.className = 'ins-grp-x'; s.textContent = extra; td.appendChild(s); }
  };
  const metaCell = (tr, text) => { const td = sktCell(tr, 'ins-r skt-tok'); td.textContent = text; };
  const iconBtn = (text, label, onclick) => {
    const b = document.createElement('button'); b.className = 'ins-ic'; b.textContent = text;
    b.ariaLabel = label; b.title = label;
    b.onclick = e => { e.stopPropagation(); onclick(); };
    return b;
  };
  const pathCell = (tr, depth) => {
    const td = sktCell(tr, ''); const d = document.createElement('div');
    d.className = 'ins-path' + (depth ? ' sub' : '');
    if(depth){ d.style.paddingLeft = (depth * 22) + 'px'; const l = document.createElement('span'); l.className = 'l'; l.textContent = '└'; d.appendChild(l); }
    td.appendChild(d); return d;
  };
  const readersCell = (tr, names, missing) => {
    const td = sktCell(tr, ''); const ag = document.createElement('div'); ag.className = 'skt-ag';
    for(const a of names) ag.appendChild(agentDot(a, '', ''));
    for(const a of missing) ag.appendChild(agentDot(a, ' no', ''));
    td.appendChild(ag);
  };
  // 내용 미리보기 줄: 행을 누르면 바로 아래에 펼친다
  const previewRow = (tr, path) => {
    const bt = sktRow(tbody, 'ins-box'); const td = sktCell(bt, ''); td.colSpan = COLS;
    const pre = document.createElement('div'); pre.className = 'content'; td.appendChild(pre);
    const toggle = () => showContent(path, pre, null);
    tr.onclick = toggle;
    return toggle;
  };
  const relRow = (doc, depth) => {
    const tr = sktRow(tbody, 'clickable');
    const d = pathCell(tr, depth);
    const nm = document.createElement('span'); nm.textContent = inProject(doc); nm.title = home(doc); d.appendChild(nm);
    const td = sktCell(tr, ''); const dim = document.createElement('span'); dim.className = 'ins-dim';
    dim.textContent = t().related_doc + ' · ' + t().ins_on_call; dim.title = t().related_doc_tip; td.appendChild(dim);
    sktCell(tr, '').appendChild(insDot('ref', t().ins_ref));
    metaCell(tr, '—'); metaCell(tr, '—');
    const toggle = previewRow(tr, doc);
    sktCell(tr, '').appendChild(iconBtn('↗', t().ins_open, toggle));
  };
  const relDocs = (f, depth) => {
    const rel = f.related || [];
    if(!rel.length) return;
    if(rel.length <= INS_REL_FOLD){ for(const doc of rel) relRow(doc, depth); return; }
    const key = JSON.stringify([p.project_dir, f.path]);
    const open = !!insRelOpen[key];
    const tr = sktRow(tbody, 'clickable');
    const d = pathCell(tr, depth);
    if(open) d.appendChild(document.createTextNode(t().ins_rel_all(rel.length)));
    else {
      d.appendChild(document.createTextNode(inProject(rel[0]) + ' '));
      const more = document.createElement('span'); more.className = 'ins-dim'; more.textContent = t().ins_rel_more(rel.length - 1); d.appendChild(more);
    }
    const td = sktCell(tr, ''); const dim = document.createElement('span'); dim.className = 'ins-dim'; dim.textContent = t().ins_on_call; td.appendChild(dim);
    sktCell(tr, '').appendChild(insDot('ref', t().ins_ref));
    metaCell(tr, '—'); metaCell(tr, '—');
    const flip = () => { insRelOpen[key] = !open; redraw(); };
    tr.onclick = flip;
    sktCell(tr, '').appendChild(iconBtn(open ? '▴' : '▾', t().ins_expand, flip));
    if(open) for(const doc of rel) relRow(doc, depth);
  };
  const fileRow = (f, depth) => {
    const tr = sktRow(tbody, f.exists ? 'clickable' : '');
    const d = pathCell(tr, depth);
    d.appendChild(document.createTextNode(home(f.name)));
    if(f.claude_excluded){ const s = document.createElement('span'); s.className = 'tooltag'; s.title = t().claude_excluded_tip; s.textContent = t().claude_excluded; d.appendChild(s); }
    if(f.import_unconfirmed){ const s = document.createElement('span'); s.className = 'tooltag'; s.title = t().import_unconfirmed_tip; s.textContent = t().import_unconfirmed; d.appendChild(s); }
    const names = f.exists ? readersOf(f) : [];
    readersCell(tr, names, f.exists ? INS_MAIN.filter(a => !names.includes(a)) : insTools(f.tool));
    // 상태: 없음(적) / 참조(회: 다른 파일을 가리키거나 Claude Code가 안 읽음) / 읽음(녹)
    const st = sktCell(tr, '');
    if(!f.exists) st.appendChild(insDot('miss', t().ins_none));
    else if(f.link || f.import_unconfirmed || f.claude_excluded){
      const el = insDot('ref', f.link ? '' : t().ins_ref);
      if(f.link){
        const refs = f.link.kind === 'symlink' ? [{text: '→ ' + base(f.link.target), ok: f.link.ok, path: f.link.target}]
                                               : f.link.targets.map(x => ({text: '@' + base(x.path), ok: x.ok, path: x.path}));
        refs.forEach((r, i) => {
          const s = document.createElement('span'); s.className = 'ins-ref'; s.textContent = r.text; s.title = home(r.path);
          if(!r.ok) s.style.textDecoration = 'line-through';
          if(i) el.appendChild(document.createTextNode(' '));
          el.appendChild(s);
        });
      }
      st.appendChild(el);
    } else st.appendChild(insDot('', t().ins_read));
    metaCell(tr, f.exists ? insSize(f.size) : '—');
    metaCell(tr, f.exists ? fmtTime(f.mtime) : '—');
    const act = sktCell(tr, '');
    if(f.exists){
      act.appendChild(iconBtn('↗', t().ins_open, previewRow(tr, f.path)));
    } else {
      const key = 'ins:' + f.path;
      const ht = sktRow(tbody, 'skt-help'); const hd = sktCell(ht, ''); hd.colSpan = COLS;
      const hint = document.createElement('div'); hint.className = 'note help-box';
      hint.textContent = t().ins_howto(home(f.name), insTools(f.tool)[0] || '');
      hd.appendChild(hint);
      const show = () => { ht.style.display = helpOpen[key] ? '' : 'none'; };
      const b = iconBtn('?', t().ins_howto_btn, () => { helpOpen[key] = !helpOpen[key]; b.ariaExpanded = String(!!helpOpen[key]); show(); });
      b.ariaExpanded = String(!!helpOpen[key]);
      show(); act.appendChild(b);
    }
    relDocs(f, depth + 1);
    if(depth < 4) for(const ch of children.get(f.path) || []) fileRow(ch, depth + 1);
  };
  for(const scope of ['global', 'project']){
    if(insFilter !== 'all' && insFilter !== scope && insFilter !== 'none') continue;
    const list = insFilter === 'none' ? files.filter(f => f.scope === scope && !f.exists)
                                      : files.filter(f => f.scope === scope && !nested.has(f.path));
    if(!list.length) continue;
    group(scope === 'global' ? t().scope_global : t().scope_project + ' · ', scope === 'project' && baseName(p.project_dir));
    for(const f of list) fileRow(f, 0);
  }
  if(insFilter === 'all' && agents.length){
    group(t().agents_head + ' · ' + agents.length + ' ', '(.claude/agents)');
    for(const a of agents){
      const tr = sktRow(tbody, 'clickable');
      const td = sktCell(tr, ''); const d = document.createElement('div'); d.className = 'ins-path'; d.textContent = baseName(a.path); d.title = a.name;
      td.appendChild(d);
      if(a.desc){ const s = document.createElement('div'); s.className = 'skt-sub ins-desc'; s.textContent = a.desc; s.title = a.desc; td.appendChild(s); }
      readersCell(tr, ['Claude Code'], INS_MAIN.filter(x => x !== 'Claude Code'));
      sktCell(tr, '').appendChild(insDot('', t().ins_read));
      metaCell(tr, '—'); metaCell(tr, '—');
      sktCell(tr, '').appendChild(iconBtn('↗', t().ins_open, previewRow(tr, a.path)));
    }
  }
  table.appendChild(tbody); box.appendChild(table); c.appendChild(box);
  if(insFilter === 'all' && !agents.length){
    const note = document.createElement('div'); note.className = 'empty';
    note.style.marginTop = '14px';
    note.textContent = t().no_subagents;
    c.appendChild(note);
  }
}

