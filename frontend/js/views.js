import * as api from './api.js';
import { navigate } from './router.js';
import { toast } from './components.js';

let currentCursor = null;
let currentTraceId = null;
let currentSpanId = null;

function timeAgo(dateStr) {
  if (!dateStr) return '—';
  const diff = Date.now() - new Date(dateStr).getTime();
  const mins = Math.floor(diff / 60000);
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h ago`;
  const days = Math.floor(hrs / 24);
  return `${days}d ago`;
}

function durationMs(start, end) {
  if (!start || !end) return '—';
  return `${(new Date(end) - new Date(start)).toLocaleString()}ms`;
}

function truncId(id) {
  return id ? id.slice(0, 8) : '—';
}

function statusBadge(status) {
  const cls = status === 'success' ? 'badge-success' : status === 'error' ? 'badge-error' : 'badge-muted';
  return `<span class="badge ${cls}">${status || 'unknown'}</span>`;
}

// ── Trace List ──
export async function loadTraces(opts = {}) {
  const tbody = document.getElementById('trace-tbody');
  const empty = document.getElementById('trace-empty');
  const loading = document.getElementById('trace-loading');
  const loadMore = document.getElementById('btn-load-more');

  if (!opts.append) {
    tbody.innerHTML = '';
    loading.classList.remove('hidden');
    empty.classList.add('hidden');
  }

  try {
    const agentFilter = document.getElementById('filter-agent')?.value?.trim();
    const data = await api.listTraces({
      cursor: opts.append ? currentCursor : null,
      limit: 20,
      agentName: agentFilter || undefined,
    });

    loading.classList.add('hidden');

    if (!data.traces?.length && !opts.append) {
      empty.classList.remove('hidden');
      loadMore.classList.add('hidden');
      return;
    }

    for (const t of data.traces) {
      const tr = document.createElement('tr');
      tr.innerHTML = `
        <td>${statusBadge(t.status)}</td>
        <td>${t.agent_name || '—'}</td>
        <td class="mono tooltip" data-tip="${t.id}">${truncId(t.id)}</td>
        <td class="mono">${durationMs(t.started_at, t.ended_at)}</td>
        <td class="mono">${t.total_tokens ?? '—'}</td>
        <td>${t.model_used || '—'}</td>
        <td>${timeAgo(t.started_at)}</td>
      `;
      tr.addEventListener('click', () => navigate(`#/traces/${t.id}`));
      tbody.appendChild(tr);
    }

    currentCursor = data.next_cursor;
    if (currentCursor) {
      loadMore.classList.remove('hidden');
    } else {
      loadMore.classList.add('hidden');
    }
  } catch (err) {
    loading.classList.add('hidden');
    toast(`Failed to load traces: ${err.message}`, 'error');
    if (!opts.append) {
      empty.classList.remove('hidden');
      empty.querySelector('p').textContent = `Error: ${err.message}`;
    }
  }
}

// ── Trace Detail ──
export async function loadTraceDetail(traceId) {
  currentTraceId = traceId;
  const title = document.getElementById('detail-title');
  const meta = document.getElementById('detail-meta');
  const waterfall = document.getElementById('span-waterfall');

  title.textContent = `Trace ${truncId(traceId)}`;
  meta.innerHTML = '<div class="loading-state"><div class="spinner"></div></div>';
  waterfall.innerHTML = '';

  try {
    const data = await api.getTrace(traceId);
    const t = data;

    meta.innerHTML = `
      <div class="meta-card"><div class="meta-label">Agent</div><div class="meta-value">${t.agent_name}</div></div>
      <div class="meta-card"><div class="meta-label">Status</div><div class="meta-value">${statusBadge(t.status)}</div></div>
      <div class="meta-card"><div class="meta-label">Duration</div><div class="meta-value mono">${durationMs(t.started_at, t.ended_at)}</div></div>
      <div class="meta-card"><div class="meta-label">Model</div><div class="meta-value">${t.model_used || '—'}</div></div>
      <div class="meta-card"><div class="meta-label">Tokens</div><div class="meta-value mono">${t.total_tokens ?? '—'}</div></div>
      <div class="meta-card"><div class="meta-label">Cost</div><div class="meta-value mono">$${(t.total_cost_usd || 0).toFixed(4)}</div></div>
      <div class="meta-card"><div class="meta-label">Started</div><div class="meta-value">${timeAgo(t.started_at)}</div></div>
    `;

    if (!t.spans?.length) {
      waterfall.innerHTML = '<div class="empty-state"><p>No spans recorded</p></div>';
      return;
    }

    const totalDur = t.spans.reduce((max, s) => {
      const d = s.ended_at && s.started_at ? new Date(s.ended_at) - new Date(s.started_at) : 0;
      return Math.max(max, d);
    }, 1);

    const parentMap = {};
    t.spans.forEach(s => {
      const pid = s.parent_span_id || 'root';
      if (!parentMap[pid]) parentMap[pid] = [];
      parentMap[pid].push(s);
    });

    function renderSpans(parentId, depth) {
      const children = parentMap[parentId] || [];
      for (const s of children) {
        const dur = s.ended_at && s.started_at ? new Date(s.ended_at) - new Date(s.started_at) : 0;
        const pct = Math.max(2, (dur / totalDur) * 100);
        const indent = depth * 24;

        const row = document.createElement('div');
        row.className = 'span-row';
        row.innerHTML = `
          <div class="span-indent" style="width:${indent}px"></div>
          <span class="span-type-badge span-type-${s.span_type || 'chain'}">${s.span_type || '?'}</span>
          <span class="span-name">${s.name || truncId(s.id)}</span>
          <span class="span-duration">${dur}ms</span>
          <div class="span-bar-track"><div class="span-bar-fill" style="width:${pct}%"></div></div>
          ${s.span_type === 'llm_call' ? `<button class="btn btn-ghost span-actions" data-span-id="${s.id}">◈ Attribution</button>` : ''}
        `;

        row.addEventListener('click', (e) => {
          if (e.target.closest('.span-actions')) {
            navigate(`#/attribution/${s.id}`);
            return;
          }
          const existing = row.nextElementSibling;
          if (existing?.classList?.contains('span-detail')) {
            existing.remove();
            return;
          }
          const detail = document.createElement('div');
          detail.className = 'span-detail';
          detail.textContent = JSON.stringify({ input: s.input_data, output: s.output_data, model: s.model, tokens: s.tokens_used }, null, 2);
          row.after(detail);
        });

        waterfall.appendChild(row);
        renderSpans(s.id, depth + 1);
      }
    }

    renderSpans('root', 0);
    const roots = t.spans.filter(s => !s.parent_span_id);
    if (!parentMap['root']?.length && roots.length) {
      roots.forEach(s => {
        parentMap[s.id] = parentMap[s.id] || [];
      });
      for (const s of roots) {
        const dur = s.ended_at && s.started_at ? new Date(s.ended_at) - new Date(s.started_at) : 0;
        const pct = Math.max(2, (dur / totalDur) * 100);
        const row = document.createElement('div');
        row.className = 'span-row';
        row.innerHTML = `
          <div class="span-indent" style="width:0"></div>
          <span class="span-type-badge span-type-${s.span_type || 'chain'}">${s.span_type || '?'}</span>
          <span class="span-name">${s.name || truncId(s.id)}</span>
          <span class="span-duration">${dur}ms</span>
          <div class="span-bar-track"><div class="span-bar-fill" style="width:${pct}%"></div></div>
          ${s.span_type === 'llm_call' ? `<button class="btn btn-ghost span-actions" data-span-id="${s.id}">◈ Attribution</button>` : ''}
        `;
        waterfall.appendChild(row);
      }
    }
  } catch (err) {
    meta.innerHTML = `<div class="empty-state"><p>Error loading trace: ${err.message}</p></div>`;
  }
}

// ── Attribution ──

const RETRIEVED_LABELS = new Set(['retrieved', 'context', 'document', 'chunk', 'memory']);

function computeMemoryInfluence(segments, scores) {
  let ragTotal = 0, queryTotal = 0;
  segments.forEach((seg, i) => {
    const label = (seg.label || '').toLowerCase();
    if (label === 'user_query') queryTotal += scores[i];
    else if ([...RETRIEVED_LABELS].some(rl => label.includes(rl))) ragTotal += scores[i];
  });
  const total = ragTotal + queryTotal;
  if (total < 0.001) return null;
  return { ragScore: ragTotal / total, queryScore: queryTotal / total, ragTotal, queryTotal };
}

function getRanks(scores) {
  const indexed = scores.map((s, i) => ({ s, i }));
  indexed.sort((a, b) => b.s - a.s);
  const ranks = new Array(scores.length);
  indexed.forEach((item, rank) => { ranks[item.i] = rank + 1; });
  return ranks;
}

let heatmapSegments = [];
let barRows = [];

function highlightBar(index) {
  barRows.forEach(r => r.classList.remove('bar-row-active'));
  const target = barRows.find(r => parseInt(r.dataset.origIndex) === index);
  if (target) target.classList.add('bar-row-active');
}

function clearBarHighlight() {
  barRows.forEach(r => r.classList.remove('bar-row-active'));
}

export async function loadAttribution(spanId) {
  currentSpanId = spanId;
  const loading = document.getElementById('attr-loading');
  const empty = document.getElementById('attr-empty');
  const result = document.getElementById('attr-result');
  const badges = document.getElementById('attr-badges');
  const heatmap = document.getElementById('attr-heatmap');
  const bars = document.getElementById('attr-bars');
  const influence = document.getElementById('attr-influence');
  const cfPanel = document.getElementById('attr-counterfactual');

  loading.classList.remove('hidden');
  empty.classList.add('hidden');
  result.classList.add('hidden');
  if (cfPanel) cfPanel.classList.add('hidden');

  try {
    const data = await api.getAttribution(spanId);
    loading.classList.add('hidden');

    const attr = data.attribution;
    result.classList.remove('hidden');

    // Confidence badge with tooltip
    const confPct = ((attr.confidence || 0) * 100).toFixed(0);
    const confClass = attr.confidence > 0.8 ? 'badge-success' : attr.confidence > 0.5 ? 'badge-warning' : 'badge-error';
    badges.innerHTML = `
      <span class="badge badge-info">${attr.method}</span>
      <span class="badge ${confClass} conf-badge" tabindex="0" aria-label="Confidence ${confPct}%">
        confidence: ${confPct}%
        <span class="conf-tooltip">Computed via ${attr.method}. Confidence ${confPct}% based on ${attr.input_segments.length} segment comparisons</span>
      </span>
      <span class="badge badge-muted">${attr.input_segments.length} segments</span>
      ${data.cached ? '<span class="badge badge-muted">cached</span>' : ''}
    `;

    const ranks = getRanks(attr.scores);
    const maxScore = Math.max(...attr.scores, 0.01);

    // Heatmap
    heatmap.innerHTML = '';
    heatmapSegments = [];
    attr.input_segments.forEach((seg, i) => {
      const text = typeof seg === 'string' ? seg : (seg.text || '');
      const label = typeof seg === 'string' ? '' : (seg.label || '');
      const norm = attr.scores[i] / maxScore;
      const opacity = 0.08 + norm * 0.72;

      const span = document.createElement('span');
      span.className = 'heatmap-segment';
      span.setAttribute('role', 'button');
      span.setAttribute('tabindex', '0');
      span.setAttribute('aria-label', `${text}, score ${attr.scores[i].toFixed(3)}, rank ${ranks[i]}`);
      span.style.background = `rgba(0, 212, 255, ${opacity})`;
      span.dataset.index = i;

      const textNode = document.createTextNode(text);
      span.appendChild(textNode);

      const scoreOverlay = document.createElement('span');
      scoreOverlay.className = 'segment-score-overlay';
      scoreOverlay.textContent = attr.scores[i].toFixed(2);
      span.appendChild(scoreOverlay);

      const tip = document.createElement('span');
      tip.className = 'segment-tooltip';
      tip.innerHTML = `Score: ${attr.scores[i].toFixed(3)} · Rank: #${ranks[i]}${label ? ` · ${label}` : ''}`;
      span.appendChild(tip);

      span.addEventListener('mouseenter', () => highlightBar(i));
      span.addEventListener('mouseleave', clearBarHighlight);
      span.addEventListener('click', () => loadCounterfactual(spanId, i, text));
      span.addEventListener('keydown', (e) => { if (e.key === 'Enter') loadCounterfactual(spanId, i, text); });

      heatmap.appendChild(span);
      heatmap.appendChild(document.createTextNode(' '));
      heatmapSegments.push(span);
    });

    // Bar chart
    const sorted = attr.input_segments
      .map((seg, i) => ({ seg: typeof seg === 'string' ? seg : (seg.text || ''), score: attr.scores[i], origIndex: i }))
      .sort((a, b) => b.score - a.score);

    bars.innerHTML = '';
    barRows = [];
    for (const { seg, score, origIndex } of sorted) {
      const pct = (score / maxScore) * 100;
      const row = document.createElement('div');
      row.className = 'bar-row';
      row.dataset.origIndex = origIndex;
      row.innerHTML = `
        <span class="bar-label" title="${seg}">${seg.length > 40 ? seg.slice(0, 40) + '…' : seg}</span>
        <div class="bar-track">
          <div class="bar-fill" style="width:${pct}%">${score.toFixed(2)}</div>
        </div>
      `;
      row.addEventListener('mouseenter', () => {
        heatmapSegments.forEach(s => s.classList.remove('heatmap-segment-active'));
        const target = heatmapSegments[origIndex];
        if (target) target.classList.add('heatmap-segment-active');
      });
      row.addEventListener('mouseleave', () => {
        heatmapSegments.forEach(s => s.classList.remove('heatmap-segment-active'));
      });
      bars.appendChild(row);
      barRows.push(row);
    }

    // Memory Influence Score
    if (influence) {
      const mi = computeMemoryInfluence(attr.input_segments, attr.scores);
      if (mi) {
        influence.classList.remove('hidden');
        const ragPct = (mi.ragScore * 100).toFixed(0);
        const queryPct = (mi.queryScore * 100).toFixed(0);
        const isHigh = mi.ragScore > 0.7;
        influence.innerHTML = `
          <h3>Memory Influence</h3>
          <div class="influence-meter">
            <div class="influence-bar-track">
              <div class="influence-bar-rag" style="width:${ragPct}%"></div>
              <div class="influence-bar-query" style="width:${queryPct}%"></div>
            </div>
            <div class="influence-labels">
              <span class="influence-label-rag">RAG Context ${ragPct}%</span>
              <span class="influence-label-query">User Query ${queryPct}%</span>
            </div>
          </div>
          ${isHigh ? '<div class="influence-warning">Agent relying heavily on retrieved context</div>' : ''}
          <div class="influence-hint">Ratio of attribution from retrieved documents vs direct user query</div>
        `;
      } else {
        influence.classList.add('hidden');
      }
    }
  } catch (err) {
    loading.classList.add('hidden');
    if (err.status === 404) {
      empty.classList.remove('hidden');
    } else {
      empty.classList.remove('hidden');
      empty.querySelector('p').textContent = `Error: ${err.message}`;
    }
  }
}

async function loadCounterfactual(spanId, segmentIndex, segmentText) {
  const cfPanel = document.getElementById('attr-counterfactual');
  if (!cfPanel) return;

  cfPanel.classList.remove('hidden');
  cfPanel.innerHTML = `
    <h3>Counterfactual Replay</h3>
    <div class="cf-status">
      <div class="spinner spinner-sm"></div>
      <span>Removing "${segmentText.length > 30 ? segmentText.slice(0, 30) + '…' : segmentText}" and re-running...</span>
    </div>
  `;
  cfPanel.scrollIntoView({ behavior: 'smooth', block: 'nearest' });

  try {
    const data = await api.getCounterfactual(spanId, segmentIndex);
    const impactPct = ((data.impact || 0) * 100).toFixed(0);
    const impactClass = data.impact > 0.5 ? 'cf-impact-high' : data.impact > 0.2 ? 'cf-impact-med' : 'cf-impact-low';

    cfPanel.innerHTML = `
      <h3>Counterfactual Replay</h3>
      <div class="cf-removed">
        <span class="cf-removed-label">Removed segment:</span>
        <span class="cf-removed-text">${data.removed_segment?.text || segmentText}</span>
      </div>
      <div class="cf-impact-row">
        <span class="cf-impact-badge ${impactClass}">${impactPct}% impact</span>
        <span class="cf-similarity">Similarity: ${((data.similarity || 0) * 100).toFixed(0)}%</span>
      </div>
      <div class="cf-comparison">
        <div class="cf-col">
          <div class="cf-col-label">Original Output</div>
          <div class="cf-col-text">${escapeHtml(data.original_output || '')}</div>
        </div>
        <div class="cf-col">
          <div class="cf-col-label">Without Segment</div>
          <div class="cf-col-text">${escapeHtml(data.counterfactual_output || '')}</div>
        </div>
      </div>
    `;
  } catch (err) {
    cfPanel.innerHTML = `
      <h3>Counterfactual Replay</h3>
      <div class="cf-error">${err.message || 'Counterfactual replay failed'}</div>
    `;
  }
}

function escapeHtml(str) {
  const div = document.createElement('div');
  div.textContent = str;
  return div.innerHTML;
}

export async function triggerCompute() {
  if (!currentSpanId) return;
  const loading = document.getElementById('attr-loading');
  const empty = document.getElementById('attr-empty');
  const computeMsg = loading?.querySelector('p');
  empty.classList.add('hidden');
  loading.classList.remove('hidden');
  if (computeMsg) computeMsg.textContent = 'Computing attribution...';

  try {
    const res = await api.triggerAttribution(currentSpanId);
    if (computeMsg) computeMsg.textContent = 'Analyzing segments...';
    toast('Attribution computation started', 'info');
    setTimeout(() => loadAttribution(currentSpanId), 3000);
  } catch (err) {
    loading.classList.add('hidden');
    empty.classList.remove('hidden');
    toast(`Compute failed: ${err.message}`, 'error');
    empty.querySelector('p').textContent = `Compute failed: ${err.message}`;
  }
}

// ── Drift ──
export async function loadDrift(agentName) {
  const content = document.getElementById('drift-result');
  const empty = document.getElementById('drift-empty');

  if (!agentName) {
    empty.classList.remove('hidden');
    content.classList.add('hidden');
    return;
  }

  empty.classList.add('hidden');
  content.classList.remove('hidden');
  content.innerHTML = '<div class="loading-state"><div class="spinner"></div></div>';

  try {
    const data = await api.getDrift(agentName);

    const klValue = data.active_alerts?.[0]?.kl_divergence ?? 0;
    const threshold = data.active_alerts?.[0]?.threshold ?? 0.15;
    const statusClass = data.is_drifting ? 'badge-warning' : data.has_baseline ? 'badge-success' : 'badge-muted';
    const statusText = data.is_drifting ? 'DRIFTING' : data.has_baseline ? 'NORMAL' : 'NO BASELINE';
    const barPct = Math.min((klValue / (threshold * 3)) * 100, 100);
    const threshPct = (threshold / (threshold * 3)) * 100;
    const barColor = data.is_drifting ? 'var(--warning)' : 'var(--success)';

    content.innerHTML = `
      <div class="drift-card">
        <div class="drift-header">
          <h2>${data.agent_name}</h2>
          <span class="badge ${statusClass}">${statusText}</span>
        </div>
        ${data.has_baseline ? `
          <div class="drift-metric">
            <span class="drift-value" style="color:${data.is_drifting ? 'var(--warning)' : 'var(--success)'}">${klValue.toFixed(4)}</span>
            <span class="drift-threshold">/ ${threshold} threshold</span>
          </div>
          <div class="drift-bar">
            <div class="drift-bar-fill" style="width:${barPct}%;background:${barColor}"></div>
            <div class="drift-bar-threshold" style="left:${threshPct}%"></div>
          </div>
          ${data.baseline ? `
            <p style="margin-top:1rem;color:var(--text-muted);font-size:0.8rem">
              Baseline: ${data.baseline.sample_count} samples, computed ${timeAgo(data.baseline.computed_at)}
            </p>
          ` : ''}
          ${data.active_alerts?.length ? `
            <p style="margin-top:0.5rem;color:var(--warning);font-size:0.8rem">
              ⚠ ${data.active_alerts.length} active alert(s) — triggered ${timeAgo(data.active_alerts[0].triggered_at)}
            </p>
          ` : ''}
        ` : `
          <p style="margin-top:1rem;color:var(--text-muted)">No baseline computed for this agent yet.</p>
          <button class="btn btn-primary" style="margin-top:1rem" onclick="window.__createBaseline('${data.agent_name}')">Create Baseline</button>
        `}
      </div>
    `;
  } catch (err) {
    content.innerHTML = `<div class="empty-state"><p>Error: ${err.message}</p></div>`;
  }
}

window.__createBaseline = async (name) => {
  try {
    await api.createBaseline(name);
    toast(`Baseline creation started for ${name}`, 'info');
    setTimeout(() => loadDrift(name), 2000);
  } catch (err) {
    toast(`Baseline failed: ${err.message}`, 'error');
  }
};

// ── Health ──
export async function loadHealth() {
  const cards = document.getElementById('health-cards');
  const metricsWrap = document.getElementById('metrics-table-wrap');

  cards.innerHTML = '<div class="loading-state"><div class="spinner"></div></div>';

  try {
    const health = await api.getHealth();

    const statusClass = health.status === 'healthy' ? 'up' : 'degraded';
    cards.innerHTML = `
      <div class="health-card">
        <div class="health-label">Status</div>
        <div class="health-value ${statusClass}">${health.status?.toUpperCase()}</div>
      </div>
      <div class="health-card">
        <div class="health-label">Database</div>
        <div class="health-value ${health.database === 'up' ? 'up' : 'down'}">${health.database?.toUpperCase()}</div>
      </div>
      <div class="health-card">
        <div class="health-label">Redis</div>
        <div class="health-value ${health.redis === 'up' ? 'up' : 'down'}">${health.redis?.toUpperCase()}</div>
      </div>
      <div class="health-card">
        <div class="health-label">Active Tasks</div>
        <div class="health-value">${health.active_tasks ?? 0}</div>
      </div>
    `;

    try {
      const metrics = await api.getMetrics();
      if (Object.keys(metrics).length) {
        let html = '<table class="data-table"><thead><tr><th>Endpoint</th><th>Requests</th><th>P50 (ms)</th><th>P99 (ms)</th><th>Avg (ms)</th></tr></thead><tbody>';
        for (const [path, m] of Object.entries(metrics)) {
          html += `<tr>
            <td class="mono">${path}</td>
            <td class="mono">${m.count}</td>
            <td class="mono">${m.p50_ms}</td>
            <td class="mono">${m.p99_ms}</td>
            <td class="mono">${m.avg_ms}</td>
          </tr>`;
        }
        html += '</tbody></table>';
        metricsWrap.innerHTML = html;
      } else {
        metricsWrap.innerHTML = '<p style="color:var(--text-muted)">No metrics collected yet</p>';
      }
    } catch {
      metricsWrap.innerHTML = '<p style="color:var(--text-muted)">Metrics require admin access</p>';
    }
  } catch (err) {
    cards.innerHTML = `
      <div class="health-card">
        <div class="health-label">Status</div>
        <div class="health-value down">UNREACHABLE</div>
      </div>
    `;
    metricsWrap.innerHTML = `<p style="color:var(--error)">Cannot reach API: ${err.message}</p>`;
  }
}
