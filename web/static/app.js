(() => {
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const fmt = (n, d = 2) => Number(n ?? 0).toLocaleString('vi-VN', { maximumFractionDigits: d });
const AGENTS = ['A01','A02','A03','A04','A05','A06','A07','A08'];
const VI = { Idle: 'Chờ', Running: 'Đang chạy', Warning: 'Cảnh báo', Completed: 'Hoàn tất', Error: 'Lỗi' };
const SERVERS = [
  { id: 'local_data', x: 24, label: 'local_data', sub: 'Đọc Excel/Word · pandas/numpy' },
  { id: 'vifc_knowledge', x: 370, label: 'vifc_knowledge', sub: 'Rule Card · truy xuất lai' },
  { id: 'office_export', x: 716, label: 'office_export', sub: 'Xuất báo cáo .docx' },
];
const USES = { A01: ['local_data'], A03: ['local_data'], A04: ['local_data'], A05: ['local_data'], A06: ['local_data'], A07: ['vifc_knowledge', 'local_data'], A08: ['office_export'] };
const MCP_VI = { idle: 'Chờ', connected: 'Đã kết nối', active: 'Đang gọi tool' };

let snap = { agents: [], mcp: {}, run: {}, logs: [], last: 0 };
let allLogs = [], lastSeq = 0, polling = false;
let aiCfg = null, aiTarget = 'ALL';

async function api(path, opt) {
  const r = await fetch(path, opt);
  if (!r.ok) { let m = r.statusText; try { m = (await r.json()).detail || m; } catch (e) {} throw new Error(m); }
  return r.json();
}
const post = (p, body) => api(p, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

/* ---------- Sơ đồ ---------- */
function drawGraph() {
  const X = (i) => 24 + 126 * i, W = 108, Y = 52, H = 168;
  let s = `<defs><marker id="ar" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 0L8 4L0 8z" fill="#5A6B7D"/></marker></defs>`;
  s += `<text x="24" y="26" font-size="13" font-weight="600" fill="#10243A">Bước 1 · Thu thập và chuẩn hóa</text>`;
  s += `<text x="534" y="26" font-size="13" font-weight="600" fill="#10243A">Bước 2 · Phân loại, hợp nhất, sàng lọc rủi ro</text>`;
  s += `<text x="912" y="26" font-size="13" font-weight="600" fill="#10243A">Bước 3 · Báo cáo</text>`;
  [519, 897].forEach((x) => (s += `<line x1="${x}" y1="8" x2="${x}" y2="${Y + H + 6}" stroke="#C9D3DC" stroke-dasharray="3 4"/>`));
  const byId = Object.fromEntries(snap.agents.map((a) => [a.id, a]));
  const srvCx = (id) => SERVERS.find((v) => v.id === id).x + 150;
  // stubs
  AGENTS.forEach((id, i) => {
    (USES[id] || []).forEach((sv, k) => {
      const on = byId[id]?.status === 'Running';
      const cx = X(i) + W / 2 + (k ? 10 : 0), ey = 250 + ((i + k * 2) % 4) * 11, tx = srvCx(sv) + (i - 3.5) * 9;
      s += `<path class="stub ${on ? 'on' : ''}" d="M${cx} ${Y + H} V${ey} H${tx} V330"/>`;
    });
  });
  // arrows between nodes
  for (let i = 0; i < 7; i++) s += `<line x1="${X(i) + W}" y1="${Y + 70}" x2="${X(i + 1) - 2}" y2="${Y + 70}" stroke="#5A6B7D" marker-end="url(#ar)"/>`;
  // nodes
  AGENTS.forEach((id, i) => {
    const a = byId[id] || { id, name: id, status: 'Idle', ai: '-', records_in: 0, records_out: 0, tokens: 0, elapsed: 0, message: '', heavy: false };
    const words = a.name.replace('AML / ', 'AML/').split(' ');
    const mid = Math.ceil(words.length / 2), l1 = words.slice(0, mid).join(' '), l2 = words.slice(mid).join(' ');
    const cx = X(i) + W / 2;
    s += `<g class="node st-${a.status} ${a.heavy ? 'heavy' : ''}" transform="translate(0,0)">
      <title>${esc(a.id + ' · ' + a.name + ' — ' + (a.message || VI[a.status]))}</title>
      <rect class="body" x="${X(i)}" y="${Y}" width="${W}" height="${H}"/>
      <rect class="bar" x="${X(i)}" y="${Y}" width="${W}" height="6"/>
      <text x="${cx}" y="${Y + 34}" text-anchor="middle" font-size="19" font-weight="700" fill="#10243A">${a.id}</text>
      <text x="${cx}" y="${Y + 54}" text-anchor="middle" font-size="11.5" fill="#10243A">${esc(l1)}</text>
      <text x="${cx}" y="${Y + 68}" text-anchor="middle" font-size="11.5" fill="#10243A">${esc(l2)}</text>
      <text x="${cx}" y="${Y + 94}" text-anchor="middle" font-size="12" font-weight="600" fill="${a.status === 'Error' ? '#B3261E' : a.status === 'Warning' ? '#B26A00' : a.status === 'Running' ? '#0A6C87' : a.status === 'Completed' ? '#2B7A4B' : '#5A6B7D'}">${VI[a.status]}</text>
      <text x="${cx}" y="${Y + 112}" text-anchor="middle" font-size="11" fill="#5A6B7D">AI: ${a.ai}</text>
      <text x="${cx}" y="${Y + 130}" text-anchor="middle" font-size="11" fill="#10243A">${a.status === 'Idle' ? '—' : fmt(a.records_in, 0) + ' → ' + fmt(a.records_out, 0)}</text>
      <text x="${cx}" y="${Y + 147}" text-anchor="middle" font-size="10.5" fill="#5A6B7D">${a.status === 'Idle' ? '' : a.elapsed + 's · ' + fmt(a.tokens, 0) + ' tok'}</text>
    </g>`;
  });
  // servers
  SERVERS.forEach((v) => {
    const st = snap.mcp[v.id] || 'idle', act = st === 'active';
    s += `<g><rect x="${v.x}" y="330" width="300" height="70" fill="${act ? '#EFEAFB' : '#fff'}" stroke="#5B4B8A" stroke-width="${act ? 2 : 1}"/>
      <circle cx="${v.x + 18}" cy="352" r="5" fill="${st === 'idle' ? '#9AA9B7' : act ? '#5B4B8A' : '#2B7A4B'}"/>
      <text x="${v.x + 32}" y="357" font-size="14" font-weight="600" fill="#10243A" class="mono">${v.label}</text>
      <text x="${v.x + 18}" y="378" font-size="11.5" fill="#5A6B7D">${v.sub}</text>
      <text x="${v.x + 18}" y="393" font-size="11" fill="#5B4B8A">MCP · ${MCP_VI[st] || st}</text></g>`;
  });
  $('graph').innerHTML = s;
}

/* ---------- Kết quả ---------- */
function drawResults() {
  const sm = snap.run.summary;
  if (!sm || !(sm.master_records || sm.evaluation)) { $('results').classList.add('hidden'); return; }
  $('results').classList.remove('hidden');
  const hi = (sm.alert_levels.HIGH || 0) + (sm.alert_levels.CRITICAL || 0);
  const cell = (n, l) => `<div class="px-4 py-3"><div class="text-2xl font-semibold">${n}</div><div class="text-xs" style="color:var(--muted)">${l}</div></div>`;
  $('stats').innerHTML = cell(fmt(sm.raw_records, 0), 'Bản ghi gốc · ' + sm.agencies + ' cơ quan') + cell(fmt(sm.master_records, 0), 'Bản ghi duy nhất sau hợp nhất')
    + cell(fmt(sm.dedupe.removed ?? 0, 0), 'Bản ghi trùng đã loại') + cell(Object.values(sm.alert_levels).reduce((a, b) => a + b, 0) + (hi ? ` (${hi} cấp cao)` : ''), 'Cảnh báo AML/CFT') + cell(fmt(sm.validation_issues, 0), 'Cảnh báo chất lượng dữ liệu');
  const ev = sm.evaluation;
  $('eval').classList.toggle('hidden', !ev);
  if (ev) {
    const S = ev.summary, st = (x) => (x && x.n ? fmt(x.mean, 1) : '—');
    $('evalTitle').textContent = `Đánh giá ${ev.project_type}: ${S.n_projects} dự án · ${S.n_investors} đơn vị đầu tư`;
    const k = (l, v) => `<div><span style="color:var(--muted)">${l}</span><br><b>${v}</b></div>`;
    $('evalKpi').innerHTML = k('Vốn cam kết / đã giải ngân', `${fmt(S.committed_bn, 1)} / ${fmt(S.disbursed_bn, 1)} tỷ VNĐ (${S.disb_rate == null ? '—' : fmt(S.disb_rate * 100, 1) + '%'})`)
      + k('Thời gian phê duyệt hồ sơ vốn (TB)', st(S.approval_days) + ' ngày') + k('Thời gian cấp phép (TB)', st(S.permit_days) + ' ngày')
      + k('Việc làm tăng thêm', fmt(S.jobs_added_total, 0)) + k('Tỷ lệ đơn vị vi phạm', `${S.projects_with_violation}/${S.denominator_projects} (${S.violation_rate_projects == null ? '—' : fmt(S.violation_rate_projects * 100, 1) + '%'})`)
      + k('Số lần vi phạm (chưa khắc phục)', `${S.violations_total} (${S.violations_unresolved})`);
    $('evalRows').innerHTML = ev.projects.map((p) => `<tr><td class="mono text-xs">${esc(p.project_id)}</td><td>${esc(p.investor_name)}</td><td>${esc(p.funding_sources.join(', '))}</td><td>${fmt(p.committed_bn, 1)}</td><td>${p.disb_rate == null ? '—' : fmt(p.disb_rate * 100, 1) + '%'}</td><td>${p.progress_pct ?? '—'}%</td><td>${p.permit_days ?? '—'}</td><td>${p.approval_days.length ? p.approval_days.join(', ') : '—'}</td><td>${p.jobs_added ?? '—'}</td><td>${p.violations_count}${p.unresolved_violations ? ' (' + p.unresolved_violations + ' chưa KP)' : ''}</td></tr>`).join('');
  }
  $('pillars').innerHTML = Object.values(sm.pillars).map((p) => `<tr><td>${esc(p.label)}</td><td>${fmt(p.n, 0)}</td><td>${fmt(p.sum_bn)}</td></tr>`).join('');
  $('agencies').innerHTML = Object.entries(sm.dedupe.by_agency || {}).map(([a, v]) => `<tr><td>${esc(a)}</td><td>${v.raw}</td><td>${v.dup_removed}</td><td>${v.unique}</td></tr>`).join('');
  $('alerts').innerHTML = sm.alerts.length ? sm.alerts.map((a) => `<details class="panel px-3 py-2"><summary class="flex flex-wrap items-center gap-2"><span class="chip lv-${a.level}">${a.level}</span><b>${esc(a.alert_id)}</b><span>${esc(a.title)}</span><span class="ml-auto text-sm" style="color:var(--muted)">${fmt(a.total_bn_vnd)} tỷ VNĐ</span></summary>
      <p class="text-sm mt-2">${esc(a.rationale)}</p><p class="text-sm mt-1"><b>Kiến nghị:</b> ${esc(a.recommendation)}</p>
      <p class="text-xs mt-2" style="color:var(--muted)">Bằng chứng: ${esc(a.evidence)}</p>
      <p class="text-xs mt-1 mono">Bản ghi: ${esc(a.record_ids.join(', '))}</p>
      <p class="text-xs mt-1">Thẻ luật: ${a.rules.map((r) => `<span class="chip" style="color:var(--violet)" title="${esc(r.topic)}">${esc(r.rule_id)} · ${r.score.toFixed(2)}</span>`).join(' ')}</p></details>`).join('')
    : '<p class="text-sm" style="color:var(--muted)">Không phát hiện cảnh báo.</p>';
  if (sm.report) { $('dl').href = '/api/outputs/' + encodeURIComponent(sm.report); $('dl').classList.remove('hidden'); } else $('dl').classList.add('hidden');
}

/* ---------- Logs ---------- */
function drawLogs() {
  const ag = $('logAgent').value, warn = $('logWarn').checked;
  const rows = allLogs.filter((l) => (!ag || l.agent === ag) && (!warn || l.level !== 'INFO')).slice(-700);
  const body = $('logBody'), near = body.scrollHeight - body.scrollTop - body.clientHeight < 80;
  body.innerHTML = rows.map((l) => {
    let d = '';
    if (l.data && l.data.traceback) d = `<details open><summary>Traceback</summary><pre class="whitespace-pre-wrap">${esc(l.data.traceback)}</pre></details>`;
    else if (l.data && l.kind !== 'tokens' && l.kind !== 'mcp_tool') d = `<details><summary>chi tiết</summary><pre class="whitespace-pre-wrap">${esc(JSON.stringify(l.data, null, 1)).slice(0, 4000)}</pre></details>`;
    return `<div class="log-row log-${l.level}"><span style="color:var(--muted)">${l.ts}</span> <b>${esc(l.agent)}</b> <span style="color:var(--violet)">${esc(l.kind)}</span> ${esc(l.msg)}${d}</div>`;
  }).join('');
  if (near) body.scrollTop = body.scrollHeight;
  const ks = [...allLogs].reverse().find((l) => l.data && l.data.key_status);
  $('keyStrip').textContent = ks ? `${ks.agent} · ` + ks.data.key_status.map((k) => `Key ${k.key}: ${k.state === 'cooldown' ? 'cooldown ' + k.cooldown_left + 's' : k.state}`).join(' | ') : 'Xoay vòng key: chưa có lượt gọi Gemini';
  $('logBadge').textContent = allLogs.length ? `(${allLogs.length})` : '';
}

/* ---------- Polling ---------- */
async function poll() {
  if (polling) return; polling = true;
  try {
    const d = await api('/api/state?since=' + lastSeq);
    if (d.last < lastSeq) { allLogs = []; lastSeq = 0; }
    snap = d; lastSeq = d.last; if (d.logs.length) allLogs.push(...d.logs);
    drawGraph(); drawResults(); drawLogs();
    const r = d.run, chip = $('runChip');
    const m = { idle: ['Chưa chạy', 'var(--muted)'], running: ['Đang chạy…', 'var(--teal)'], done: ['Hoàn tất', 'var(--green)'], error: ['Lỗi: ' + (r.error || ''), 'var(--red)'] }[r.status] || ['', ''];
    chip.textContent = m[0]; chip.style.color = m[1];
    $('btnRun').disabled = r.status === 'running';
    if (r.status !== 'running' && window._wasRunning) { loadOuts(); loadSources(); }
    window._wasRunning = r.status === 'running';
  } catch (e) { $('runChip').textContent = 'Mất kết nối server'; } finally { polling = false; }
}

/* ---------- Hành động ---------- */
async function loadOuts() {
  try { const o = await api('/api/outputs'); $('outs').innerHTML = o.length ? o.slice(0, 8).map((f) => `<li><a class="underline" href="/api/outputs/${encodeURIComponent(f.file)}">${esc(f.file)}</a> <span class="text-xs" style="color:var(--muted)">${f.mtime}</span></li>`).join('') : '<li style="color:var(--muted)">Chưa có báo cáo. Chạy quét để tạo file Word.</li>'; } catch (e) {}
}
async function loadSources() { try { $('srcCount').textContent = (await api('/api/sources')).count; } catch (e) {} }

$('btnRun').onclick = async () => {
  const fd = new FormData();
  [...$('files').files].forEach((f) => fd.append('files', f));
  fd.append('text', $('paste').value); fd.append('only_uploaded', $('onlyUp').checked); fd.append('project_type', $('ptype').value);
  $('runMsg').textContent = 'Đang gửi…';
  try {
    const r = await api('/api/run', { method: 'POST', body: fd });
    $('runMsg').textContent = r.scope === 'uploaded' ? `Quét ${r.uploaded.length} phần vừa nạp.` : 'Quét toàn bộ kho dữ liệu server local.';
    allLogs = []; lastSeq = 0; $('files').value = '';
  } catch (e) { $('runMsg').textContent = e.message; }
};

const open = (id) => { $(id).classList.remove('hidden'); $(id).classList.add('flex'); };
const close = (id) => { $(id).classList.add('hidden'); $(id).classList.remove('flex'); };
document.querySelectorAll('[data-close]').forEach((b) => (b.onclick = () => close(b.dataset.close)));
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') { ['mAI', 'mRules'].forEach(close); $('logs').classList.remove('open'); } });
$('btnLogs').onclick = () => $('logs').classList.toggle('open');
$('btnLogClose').onclick = () => $('logs').classList.remove('open');
$('logAgent').innerHTML = '<option value="">Tất cả Agent</option>' + ['HOST', 'RULES', ...AGENTS].map((a) => `<option>${a}</option>`).join('');
$('logAgent').onchange = $('logWarn').onchange = drawLogs;

/* ---------- Modal AI ---------- */
function showProv() { const g = document.querySelector('input[name=prov]:checked').value === 'gemini'; $('boxGem').classList.toggle('hidden', !g); $('boxLoc').classList.toggle('hidden', g); }
document.querySelectorAll('input[name=prov]').forEach((r) => (r.onchange = showProv));
function setSel(sel, list, cur) { const L = [...new Set([cur, ...list].filter(Boolean))]; sel.innerHTML = L.map((m) => `<option ${m === cur ? 'selected' : ''}>${esc(m)}</option>`).join(''); }
function fillForm() {
  const c = aiCfg.agents[aiTarget === 'ALL' ? 'A01' : aiTarget];
  document.querySelector(`input[name=prov][value=${c.provider}]`).checked = true; showProv();
  ['k1', 'k2', 'k3'].forEach((id, i) => ($(id).value = c.keys[i] || ''));
  setSel($('gModel'), ['gemini-2.5-flash', 'gemini-2.5-pro', 'gemini-2.5-flash-lite'], c.model);
  $('lUrl').value = c.base_url; setSel($('lModel'), [], c.local_model);
}
function drawTargets() {
  $('aiTargets').innerHTML = ['ALL', ...AGENTS].map((t) => `<button class="btn ${t === aiTarget ? 'btn-primary' : ''}" data-t="${t}">${t === 'ALL' ? 'Tất cả 8 Agent' : t}</button>`).join('');
  $('aiTargets').querySelectorAll('button').forEach((b) => (b.onclick = () => { aiTarget = b.dataset.t; drawTargets(); fillForm(); }));
  $('aiTable').innerHTML = AGENTS.map((a) => { const c = aiCfg.agents[a]; return `<tr><td>${a}</td><td>${c.provider === 'gemini' ? 'Gemini' : 'Local'}</td><td class="mono text-xs">${esc(c.provider === 'gemini' ? c.model : c.local_model || '—')}</td><td>${c.provider === 'gemini' ? c.has_keys.filter(Boolean).length + '/3' : '—'}</td></tr>`; }).join('');
}
$('btnAI').onclick = async () => {
  aiCfg = await api('/api/ai-config');
  if (aiCfg.read_only) return;
  drawTargets(); fillForm(); $('keyRes').innerHTML = ''; $('aiMsg').textContent = ''; open('mAI');
};
$('btnCheck').onclick = async () => {
  $('keyRes').textContent = 'Đang kiểm tra…';
  try {
    const r = await post('/api/ai/check-keys', { keys: ['k1', 'k2', 'k3'].map((i) => $(i).value.trim()) });
    const col = { live: 'var(--green)', rate_limited: 'var(--amber)', dead: 'var(--red)', error: 'var(--red)', empty: 'var(--muted)' };
    $('keyRes').innerHTML = r.keys.map((k) => `<span style="color:${col[k.status]}" title="${esc(k.detail)}">Key ${k.key}: ${k.status === 'live' ? 'sống' : k.status === 'empty' ? 'trống' : k.status === 'rate_limited' ? '429' : 'lỗi'}</span>`).join('');
    if (r.models.length) setSel($('gModel'), r.models, $('gModel').value);
  } catch (e) { $('keyRes').textContent = e.message; }
};
$('btnLocal').onclick = async () => {
  $('locRes').textContent = 'Đang kết nối…';
  try { const r = await post('/api/ai/local-models', { base_url: $('lUrl').value.trim() }); setSel($('lModel'), r.models, r.models[0]); $('locRes').textContent = r.models.length + ' model đang chạy'; } catch (e) { $('locRes').textContent = e.message; }
};
$('btnSaveAI').onclick = async () => {
  const prov = document.querySelector('input[name=prov]:checked').value;
  try {
    aiCfg = await post('/api/ai-config', { agents: aiTarget === 'ALL' ? AGENTS : [aiTarget], provider: prov, keys: ['k1', 'k2', 'k3'].map((i) => $(i).value.trim()), model: $('gModel').value, base_url: $('lUrl').value.trim(), local_model: $('lModel').value });
    drawTargets(); $('aiMsg').textContent = 'Đã lưu.';
  } catch (e) { $('aiMsg').textContent = e.message; }
};

/* ---------- Modal luật ---------- */
async function loadRules() {
  try { const r = await api('/api/rules'); $('ruTable').innerHTML = r.rules.map((c) => `<tr><td class="mono text-xs">${esc(c.rule_id)}</td><td>${esc(c.topic)}</td><td>${c.soft_threshold ?? '—'}</td><td class="text-xs" style="color:var(--muted)">${esc((c.source_ref || '').slice(0, 60))}</td></tr>`).join(''); } catch (e) { $('ruMsg').textContent = e.message; }
}
$('btnRules').onclick = () => { open('mRules'); loadRules(); };
$('btnCompress').onclick = async () => {
  $('ruMsg').textContent = 'Đang nén…'; $('btnCompress').disabled = true;
  try { const r = await post('/api/rules/compress', { text: $('ruText').value, source_name: $('ruName').value }); $('ruMsg').textContent = `${r.blocks} khối → ${r.cards} thẻ (AI xử lý ${r.ai_blocks} khối). Tổng kho: ${r.total} thẻ.`; $('ruText').value = ''; loadRules(); }
  catch (e) { $('ruMsg').textContent = e.message; } finally { $('btnCompress').disabled = false; }
};

drawGraph(); loadOuts(); loadSources(); poll(); setInterval(poll, 1000);
api('/api/ai-config').then((cfg) => {
  if (!cfg.read_only) return;
  $('btnAI').classList.add('hidden');
  $('btnCompress').disabled = true;
  $('btnCompress').title = 'Nạp luật bị khóa trên bản demo công khai';
  $('ruName').disabled = true;
  $('ruText').disabled = true;
  $('ruMsg').textContent = 'Chức năng nạp luật bị khóa trên bản demo công khai.';
}).catch(() => {});
})();
