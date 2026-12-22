import { appState, shelfFilters, AI_FALLBACK_TEXT, LOCAL_RERANK_FALLBACK_TEXT, SHELF_FILTER_GROUPS } from './state.js';
import { generatePaginationItems } from './shelf_render.js';
import { fillShelfGrid, renderHomeNav } from './home.js';
import { updateOrganizeBanner, renderRunsTable } from './organize.js';

export function aiRerankOn() {
  try { return localStorage.getItem('aiRerank') !== '0'; } catch (e) { return true; }
}

export function setAiRerank(on) {
  try { localStorage.setItem('aiRerank', on ? '1' : '0'); } catch (e) {}
  ['shelf-ai-toggle', 'interest-ai-toggle', 'm-ai-toggle'].forEach(id => {
    const el = /** @type {HTMLInputElement | null} */ (document.getElementById(id));
    if (el) el.checked = on;
  });
}


export async function aiRerankItems(query, items) {
  const head = items.slice(0, 20);
  try {
    const r = await fetch('/api/search/ai_rerank', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ query, ids: head.map(b => b.id) }),
    });
    const d = await r.json();
    if (!d.ok) return { items, status: AI_FALLBACK_TEXT[d.reason] || AI_FALLBACK_TEXT.error, ok: false };
    const byId = new Map(head.map(b => [b.id, b]));
    const ranked = d.ids.map(id => byId.get(id)).filter(Boolean);
    ranked.forEach((b, i) => {
      b.rank = i + 1;
      const sc = d.scores[String(b.id)];
      if (sc != null) b.ai_score = sc;
    });
    return { items: ranked.concat(items.slice(20)), status: 'AI 精排完成', ok: true };
  } catch (e) {
    return { items, status: AI_FALLBACK_TEXT.error, ok: false };
  }
}

/** Reorders the first 20 books on the server's own model: free, but takes seconds. An empty status means nothing to say. */
async function localRerankItems(query, items) {
  const head = items.slice(0, 20);
  try {
    const r = await fetch('/api/search/local_rerank', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ query, ids: head.map(b => b.id) }),
    });
    const d = await r.json();
    if (!d.ok) return { items, status: LOCAL_RERANK_FALLBACK_TEXT[d.reason] ?? LOCAL_RERANK_FALLBACK_TEXT.error, ok: false };
    const byId = new Map(head.map(b => [b.id, b]));
    const ranked = d.ids.map(id => byId.get(id)).filter(Boolean);
    ranked.forEach((b, i) => { b.rank = i + 1; });
    return { items: ranked.concat(items.slice(20)), status: '本地精排完成', ok: true };
  } catch (e) {
    console.error('localRerankItems error:', e);
    return { items, status: LOCAL_RERANK_FALLBACK_TEXT.error, ok: false };
  }
}

/** Second pass over a shelf search already on screen: DeepSeek when switched on, the local model when it is off or fails. */
export async function applyShelfRerank(d, bannerHtml, reqId) {
  const info = document.getElementById('shelf-result-info');
  const base = info.innerText;
  const isStale = () => reqId !== appState.shelfReqSeq;  // a newer search replaced this one
  const show = (res) => {
    info.innerText = res.status ? `${base} · ${res.status}` : base;
    if (res.ok) fillShelfGrid(res.items, { showRank: true, isAiOrder: true, prefixHtml: bannerHtml });
  };
  let aiFailure = '';
  if (aiRerankOn()) {
    info.innerText = `${base} · AI 精排中…`;
    const res = await aiRerankItems(shelfFilters.q, d.items);
    if (isStale()) return;
    if (res.ok) { show(res); return; }
    aiFailure = res.status;
  }
  info.innerText = `${base} · 本地精排中…`;
  const res = await localRerankItems(shelfFilters.q, d.items);
  if (isStale()) return;
  if (aiFailure) res.status = res.ok ? 'AI 精排没有成功，已改用本地精排' : aiFailure;
  show(res);
}

export async function loadAiUsage() {
  const el = document.getElementById('ai-usage-info');
  if (!el) return;
  try {
    const u = await (await fetch('/api/ai/usage')).json();
    if (!u.configured) { el.textContent = 'AI：未配置 DeepSeek'; return; }
    const t = u.today || {};
    el.textContent = `今日 AI 用量 ¥${u.today_capped.toFixed(2)} / ¥${u.cap}`
      + `（搜索 ¥${(t.search || 0).toFixed(2)} · 推荐 ¥${(t.recommend || 0).toFixed(2)} · 翻译 ¥${(t.translate || 0).toFixed(2)}）`
      + ` · 离线整理累计 ¥${((u.totals || {}).enrich || 0).toFixed(2)}`;
  } catch (e) {}
}

/** One filter option per configured source folder, in the desktop home's left column and the phone's filter sheet. */
function renderSourceFilters(names) {
  const group = SHELF_FILTER_GROUPS.find(g => g.key === 'source_dir');
  if (group) group.options = names.map(name => [name, name]);
  const sub = document.getElementById('st-source-names');
  if (sub) sub.innerText = names.join(' / ');
}

function countsByValue(rows, valueKey) {
  return Object.fromEntries((rows || []).map(row => [row[valueKey], row.count]));
}

/** How many books each filter value holds across the whole library, for the desktop home's left column. */
function storeLibraryCounts(d) {
  const statuses = d.reading_statuses || {};
  appState.libraryCounts = {
    library: { total: d.total_books, pending: d.pending_conflicts },
    status: { fav: d.favorite_count, reading: statuses.reading || 0, want: statuses.want || 0, read: statuses.read || 0 },
    category: countsByValue(d.categories, 'category'),
    format: Object.fromEntries((d.formats || []).map(row => [String(row.format || '').toLowerCase(), row.count])),
    source_dir: countsByValue(d.sources, 'source'),
    language: d.languages || {},
  };
  renderHomeNav();
}

export async function loadStats() {
  try {
    const r = await fetch('/api/stats');
    const d = await r.json();
    document.getElementById('st-total-books').innerText = d.total_books.toLocaleString();
    document.getElementById('st-total-files').innerText = `物理文件 ${d.total_files.toLocaleString()} 个`;
    document.getElementById('st-merged').innerText = d.duplicates_merged.toLocaleString();
    document.getElementById('st-size-gb').innerText = `${d.total_size_gb} GB`;
    const st = d.reading_statuses || {};
    document.getElementById('st-reading-count').innerText = (st.reading || 0).toLocaleString();
    document.getElementById('st-read-breakdown').innerText =
      `喜欢 ${d.favorite_count.toLocaleString()} · 想读 ${st.want || 0} · 已读 ${st.read || 0}`;
    document.getElementById('st-conflicts').innerText = d.pending_conflicts.toLocaleString();
    document.getElementById('nav-book-count').innerText = d.total_books.toLocaleString();

    renderSourceFilters((d.sources || []).map(s => s.source));
    storeLibraryCounts(d);

    const confBadge = document.getElementById('nav-conflict-count');
    if (d.pending_conflicts > 0) {
      confBadge.innerText = d.pending_conflicts;
      confBadge.classList.remove('hidden');
    } else {
      confBadge.classList.add('hidden');
    }

    document.getElementById('top-subtitle').innerText = `${d.total_books.toLocaleString()} 本 · ${Math.round(d.total_size_gb)} GB`
      + ` · 在读 ${(st.reading || 0).toLocaleString()} · 待审 ${d.pending_conflicts.toLocaleString()}`;

    renderRunsTable(d.recent_runs || []);
    updateOrganizeBanner(d.organize_state);
  } catch (e) {
    console.error(e);
  }
}

