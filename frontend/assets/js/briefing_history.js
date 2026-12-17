// Modal list of historically generated Daily Briefing topics across runs and dates.
import { escapeHtml } from './utils.js';
import { zhTitle } from './briefing_view.js';

const MODAL_ID = 'bf-history-modal';
const SIGNAL_LABELS = { useful: '有启发', shallow: '太浅了', off_topic: '偏题了' };
/** @type {{ items: any[], filter: 'all' | 'useful' | 'negative', loading: boolean, error: string }} */
const histState = { items: [], filter: 'all', loading: false, error: '' };
/** @type {{ onSelectRun?: (dateStr: string, runId: number, slotIdx: number) => void }} */
const histHost = {};

/** @param {{ onSelectRun?: (dateStr: string, runId: number, slotIdx: number) => void }} callbacks */
export function registerHistoryHost(callbacks) { Object.assign(histHost, callbacks); }

function ensureHistoryModal() {
  let root = document.getElementById(MODAL_ID);
  if (root) return root;
  root = document.createElement('div');
  root.id = MODAL_ID;
  root.className = 'bf-hist-backdrop';
  root.setAttribute('role', 'dialog');
  root.setAttribute('aria-modal', 'true');
  root.setAttribute('aria-label', '历史主题列表');
  root.onclick = e => { if (e.target === root) closeBriefingHistory(); };
  document.body.appendChild(root);
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && root?.classList.contains('is-open')) closeBriefingHistory();
  });
  return root;
}

/** @param {string} iso */
function formatCreatedTime(iso) {
  if (!iso) return '';
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return String(iso).slice(11, 16);
  return `${String(dt.getHours()).padStart(2, '0')}:${String(dt.getMinutes()).padStart(2, '0')}`;
}

function filteredItems() {
  if (histState.filter === 'useful') return histState.items.filter(it => it.feedback?.signal === 'useful');
  if (histState.filter === 'negative') {
    return histState.items.filter(it => it.feedback?.signal === 'shallow' || it.feedback?.signal === 'off_topic');
  }
  return histState.items;
}

/** @param {any} item */
function renderHistoryCard(item) {
  const poolText = item.slot_type === 'public' ? '公共视野' : '个人交汇';
  const poolCls = item.slot_type === 'public' ? 'pool-public' : 'pool-interest';
  const timeText = formatCreatedTime(item.created_at);
  const fb = item.feedback;
  const fbHtml = fb
    ? `<span class="bf-hist-fb is-${escapeHtml(fb.signal)}">${escapeHtml(SIGNAL_LABELS[fb.signal] || fb.signal)}${fb.note ? `：${escapeHtml(fb.note)}` : ''}</span>`
    : '<span class="bf-hist-fb is-none">未评价</span>';
  const booksHtml = (item.books || []).length
    ? `<div class="bf-hist-books">关联书目：${item.books.map((/** @type {any} */ b) => `《${escapeHtml(zhTitle(b.title))}》`).join(' · ')}</div>`
    : '';
  const perspHtml = (item.perspectives || []).length
    ? `<ul>${item.perspectives.map((/** @type {any} */ p) => `<li>${escapeHtml(p)}</li>`).join('')}</ul>`
    : '';
  return `<article class="bf-hist-card">
    <div class="bf-hist-meta">
      <span>${escapeHtml(item.brief_date)} ${timeText ? `· ${escapeHtml(timeText)}` : ''} · 版次 #${Number(item.run_id)} · §0${Number(item.slot_index) + 1}</span>
      <span class="bf-pool-tag ${poolCls}">${poolText}</span>
      ${fbHtml}
    </div>
    <h3 class="bf-hist-title">${escapeHtml(item.topic || '')}</h3>
    ${item.phenomenon ? `<p class="bf-hist-desc">${escapeHtml(item.phenomenon)}</p>` : ''}
    ${booksHtml}
    <div class="bf-hist-foot">
      <details class="bf-hist-fold"><summary>展开机制与视角</summary>
        <div class="bf-fold-body">${item.mechanism ? `<p style="margin-bottom:6px;">${escapeHtml(item.mechanism)}</p>` : ''}${perspHtml}${item.open_question ? `<blockquote class="bf-question">${escapeHtml(item.open_question)}</blockquote>` : ''}</div>
      </details>
      <button type="button" class="btn" onclick="openHistoryRun('${escapeHtml(item.brief_date)}', ${Number(item.run_id)}, ${Number(item.slot_index)})">载入该版次</button>
    </div>
  </article>`;
}

function renderHistoryModal() {
  const root = ensureHistoryModal();
  const list = filteredItems();
  const body = histState.loading
    ? '<p style="padding:18px;color:var(--text-dim);">正在加载历史主题…</p>'
    : histState.error
      ? `<div class="bf-banner is-rose"><span>${escapeHtml(histState.error)}</span></div>`
      : list.length
        ? list.map(renderHistoryCard).join('')
        : '<p style="padding:18px;color:var(--text-dim);">暂无符合条件的历史主题。</p>';
  const tabs = [['all', `全部 (${histState.items.length})`], ['negative', '待优化 / 差评'], ['useful', '有启发']]
    .map(([k, lbl]) => `<button type="button" class="chip${histState.filter === k ? ' active' : ''}" onclick="setBriefingHistoryFilter('${k}')">${lbl}</button>`)
    .join('');
  root.innerHTML = `<div class="bf-hist-sheet">
    <div class="bf-hist-head"><div><strong>历史主题列表</strong><span class="bf-hist-sub">保留历次生成主题、配书及当时评价</span></div><button type="button" class="btn" onclick="closeBriefingHistory()">✕ 关闭</button></div>
    <div class="bf-hist-filters">${tabs}</div>
    <div class="bf-hist-list">${body}</div>
  </div>`;
}

export async function openBriefingHistory() {
  const root = ensureHistoryModal();
  root.classList.add('is-open');
  histState.loading = true; histState.error = '';
  renderHistoryModal();
  try {
    const resp = await fetch('/api/briefing/history?limit=80', { cache: 'no-store' });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(data.detail || `加载历史主题失败 (${resp.status})`);
    histState.items = Array.isArray(data.items) ? data.items : [];
  } catch (err) {
    histState.error = /** @type {Error} */ (err).message;
  } finally {
    histState.loading = false;
    if (root.classList.contains('is-open')) renderHistoryModal();
  }
}

export function closeBriefingHistory() {
  document.getElementById(MODAL_ID)?.classList.remove('is-open');
}

/** @param {'all' | 'useful' | 'negative'} filter */
export function setBriefingHistoryFilter(filter) {
  histState.filter = filter;
  renderHistoryModal();
}

/** @param {string} dateStr @param {number} runId @param {number} slotIdx */
export async function openHistoryRun(dateStr, runId, slotIdx = 0) {
  closeBriefingHistory();
  await histHost.onSelectRun?.(dateStr, runId, slotIdx);
}
