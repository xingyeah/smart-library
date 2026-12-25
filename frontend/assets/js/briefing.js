// Daily Briefing: 3-pane Broadsheet Folio workbench controller, polling state machine, and mutations.
import { appState, isEinkMode, jumpBehavior } from './state.js';
import { escapeHtml, showMobileNotice } from './utils.js';
import { registerBriefingHost, renderBriefingPanel } from './briefing_panel.js';
import { registerHistoryHost } from './briefing_history.js';
import {
  buildBriefingMarkdown, buildCenterHtml, buildDossierBodyHtml,
  buildNavRailHtml, ensureWorkbenchShell, findVisibleBriefingSlot, safeHref,
} from './briefing_view.js';

export { safeHref };

const POLL_INTERVAL_MS = 3000;
const MAX_POLL_TICKS = 60;
const WEEKDAYS_ZH = ['星期日', '星期一', '星期二', '星期三', '星期四', '星期五', '星期六'];

/** @type {{ issue: any, todayDate: string, archiveDate: string | null, archiveDates: string[], loading: boolean, offline: boolean, isRefreshing: boolean, loadError: string, pollTimer: any, pollTicks: number, railTab: 'dossier' | 'panel', drawerOpen: boolean, activeSlotIdx: number, readSlots: Set<number>, expandedAnchors: Set<string>, busyWish: Set<string>, busyReground: Set<number>, noteDraftOpen: number | null, noteDrafts: Map<number, string>, lastRenderedDate: string }} */
const state = {
  issue: null, todayDate: '', archiveDate: null, archiveDates: [], loading: false, offline: false, isRefreshing: false, loadError: '',
  pollTimer: null, pollTicks: 0, railTab: 'dossier', drawerOpen: false,
  activeSlotIdx: 0, readSlots: new Set(), expandedAnchors: new Set(), busyWish: new Set(), busyReground: new Set(), noteDraftOpen: null, noteDrafts: new Map(), lastRenderedDate: '',
};

let todaySeq = 0, archiveSeq = 0, panelLoadedKey = '', suppressSpyUntil = 0;
const isDrawerVp = () => window.matchMedia('(max-width: 1024px)').matches;

/** @param {HTMLElement | null} el */
function animateOrient(el) {
  if (!el || isEinkMode() || window.matchMedia?.('(prefers-reduced-motion: reduce)').matches || typeof el.animate !== 'function') return;
  el.getAnimations().forEach(a => a.cancel());
  el.animate([{ opacity: 0.45, transform: 'translateY(6px)' }, { opacity: 1, transform: 'translateY(0)' }],
    { duration: 180, easing: 'cubic-bezier(0.16, 1, 0.3, 1)' });
}

export function stopBriefingPolling() {
  if (state.pollTimer) { clearTimeout(state.pollTimer); state.pollTimer = null; }
  state.pollTicks = 0;
}

function scheduleNextPoll() {
  if (state.pollTimer || state.archiveDate) return;
  if (appState.currentTab !== 'briefing' || document.body.classList.contains('app-offline')) { stopBriefingPolling(); return; }
  state.pollTimer = setTimeout(async () => {
    state.pollTimer = null;
    if (appState.currentTab !== 'briefing' || document.body.classList.contains('app-offline') || state.archiveDate) { stopBriefingPolling(); return; }
    state.pollTicks += 1;
    if (state.pollTicks >= MAX_POLL_TICKS) {
      stopBriefingPolling(); state.isRefreshing = false;
      state.loadError = '后台生成超时，可点击“立即重刷”重试或稍后查看'; renderBriefingView(false); return;
    }
    await fetchAndRenderToday(true);
  }, POLL_INTERVAL_MS);
}

registerBriefingHost({
  onSelectDate: dateStr => loadBriefingArchiveDate(dateStr),
  onBackToday: () => { state.archiveDate = null; loadBriefingView(); },
  onReconciled: () => { loadBriefingView(); },
});
registerHistoryHost({
  onSelectRun: (dateStr, runId, slotIdx) => loadBriefingArchiveDate(dateStr, runId, slotIdx),
});

/** @param {string} url @param {any} body */
async function postBriefingJson(url, body) {
  const resp = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  return { resp, data: await resp.json().catch(() => ({})) };
}

/** @param {any} data */
function syncIssueEpoch(data) {
  const sig = `${data?.brief_date || ''}|${data?.run_id || ''}|${(data?.slots || []).map((/** @type {any} */ s) => `${s.slot_index}:${s.topic || ''}`).join('|')}`;
  if (state.lastRenderedDate && state.lastRenderedDate !== sig) {
    state.readSlots.clear(); state.noteDrafts.clear(); state.noteDraftOpen = null;
    if (data?.slots?.length) state.activeSlotIdx = Number(data.slots[0].slot_index);
  }
  if (data?.brief_date || data?.slots?.length) state.lastRenderedDate = sig;
}

/** @param {string | null} dateStr @param {number | null} [runId] @param {number} [slotIdx] */
async function fetchAndRenderArchive(dateStr, runId = null, slotIdx = 0) {
  const seq = ++archiveSeq; state.loading = true; renderBriefingView(false);
  try {
    const qRun = runId ? `&run_id=${encodeURIComponent(String(runId))}` : '';
    const resp = await fetch(`/api/briefing/archive?date=${encodeURIComponent(dateStr || '')}${qRun}`, { cache: 'no-store' });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(data.detail || `加载历史早报失败 (${resp.status})`);
    if (seq !== archiveSeq || state.archiveDate !== dateStr) return;
    syncIssueEpoch(data);
    state.archiveDates = data.available_dates || state.archiveDates;
    state.issue = { ...data, today: state.todayDate || data.brief_date, is_fallback: false, latest_run: null, wishlist_sync: {} };
    state.activeSlotIdx = Number((data.slots || []).some((/** @type {any} */ s) => Number(s.slot_index) === slotIdx) ? slotIdx : (data.slots?.[0]?.slot_index ?? 0));
    state.loadError = '';
    const c = document.getElementById('bf-center-slot'), r = document.getElementById('bf-detail-rail');
    if (c) c.scrollTop = 0; if (r) r.scrollTop = 0;
  } catch (err) { if (seq === archiveSeq) state.loadError = /** @type {Error} */ (err).message; }
  finally { if (seq === archiveSeq) { state.loading = false; renderBriefingView(false); } }
}

/** @param {boolean} [isPoll] */
async function fetchAndRenderToday(isPoll = false) {
  const seq = ++todaySeq;
  if (!isPoll) { state.loading = !state.issue; renderBriefingView(false); }
  let stillNeedPoll = false;
  try {
    const [todayRes, archRes] = await Promise.all([
      fetch('/api/briefing/today', { cache: 'no-store' }),
      // A poll can supersede the first load before it lands, so keep asking until the date list is filled.
      isPoll && state.archiveDates.length ? Promise.resolve(null) : fetch('/api/briefing/archive', { cache: 'no-store' }).catch(() => null),
    ]);
    const data = await todayRes.json().catch(() => ({}));
    if (!todayRes.ok) throw new Error(data.detail || `加载每日早报失败 (${todayRes.status})`);
    if (seq !== todaySeq || state.archiveDate) return;
    if (data.today) state.todayDate = data.today;
    if (archRes?.ok) { const a = await archRes.json().catch(() => ({})); state.archiveDates = a.available_dates || []; }
    const hadSlots = (state.issue?.slots || []).length > 0;
    syncIssueEpoch(data);
    state.issue = data; state.loadError = '';
    if (!hadSlots && data.slots?.length) state.activeSlotIdx = Number(data.slots[0].slot_index);
    const runIsRunning = data.latest_run?.status === 'running', syncRunning = Boolean(data.wishlist_sync?.running);
    if (!runIsRunning) state.isRefreshing = false;
    stillNeedPoll = runIsRunning || syncRunning;
  } catch (err) {
    if (seq !== todaySeq) return;
    state.loadError = /** @type {Error} */ (err).message; state.isRefreshing = false; stillNeedPoll = false;
  } finally {
    if (seq === todaySeq) {
      state.loading = false; renderBriefingView(isPoll);
      if (stillNeedPoll && !state.archiveDate) scheduleNextPoll(); else stopBriefingPolling();
    }
  }
}

export async function loadBriefingView() {
  state.offline = document.body.classList.contains('app-offline');
  if (state.offline) { stopBriefingPolling(); renderBriefingView(false); return; }
  if (state.archiveDate) { await fetchAndRenderArchive(state.archiveDate); return; }
  await fetchAndRenderToday(false);
}

/** @param {string} dateStr @param {number | null} [runId] @param {number} [slotIdx] */
export async function loadBriefingArchiveDate(dateStr, runId = null, slotIdx = 0) {
  stopBriefingPolling();
  panelLoadedKey = '';
  if (!runId && state.todayDate && dateStr === state.todayDate) { state.archiveDate = null; await fetchAndRenderToday(false); }
  else { state.archiveDate = dateStr; await fetchAndRenderArchive(dateStr, runId, slotIdx); }
  if (isDrawerVp()) toggleBriefingDrawer(false);
}

/** @param {'dossier' | 'panel'} tab */
export function switchBriefingRailTab(tab) {
  state.railTab = tab;
  if (tab === 'panel') panelLoadedKey = '';
  if (isDrawerVp()) state.drawerOpen = true;
  renderBriefingView(false);
}

/** @param {boolean} [forceOpen] */
export function toggleBriefingDrawer(forceOpen) {
  const isMobile = isDrawerVp();
  const open = typeof forceOpen === 'boolean' ? forceOpen : !(state.railTab === 'panel' && (state.drawerOpen || !isMobile));
  state.drawerOpen = open; state.railTab = open ? 'panel' : 'dossier';
  if (open) panelLoadedKey = '';
  renderBriefingView(false);
}

/** @param {number} slotIdx @param {boolean} [scrollRow] */
export function selectBriefingSlot(slotIdx, scrollRow = false) {
  suppressSpyUntil = Date.now() + 600;
  state.activeSlotIdx = slotIdx; state.railTab = 'dossier';
  if (isDrawerVp()) state.drawerOpen = false;
  renderBriefingView(false); animateOrient(document.getElementById('bf-dossier-body'));
  const rail = document.getElementById('bf-detail-rail');
  if (rail) rail.scrollTop = 0;
  if (scrollRow) document.querySelector(`#bf-center-slot .ledger-row[data-slot="${slotIdx}"]`)?.scrollIntoView?.({ behavior: jumpBehavior(), block: 'start' });
}

export function onBriefingCenterScroll() {
  if (Date.now() < suppressSpyUntil || state.railTab !== 'dossier' || isDrawerVp()) return;
  const nextIdx = findVisibleBriefingSlot(document.getElementById('bf-center-slot'));
  if (nextIdx == null || nextIdx === state.activeSlotIdx) return;
  state.activeSlotIdx = nextIdx;
  document.querySelectorAll('#bf-center-slot .ledger-row[data-slot], #bf-nav-slot .bf-tree-item[data-slot]')
    .forEach(el => el.classList.toggle('active', Number(el.getAttribute('data-slot')) === nextIdx));
  const dosEl = document.getElementById('bf-dossier-body'), rail = document.getElementById('bf-detail-rail');
  if (dosEl) dosEl.innerHTML = buildDossierBodyHtml(state.issue, nextIdx, Boolean(state.issue?.wishlist_sync?.running), state);
  if (rail) rail.scrollTop = 0;
}

/** @param {number} slotIdx */
export function toggleBriefingRead(slotIdx) {
  if (state.readSlots.has(slotIdx)) state.readSlots.delete(slotIdx); else state.readSlots.add(slotIdx);
  renderBriefingView(false);
}
/** @param {boolean} [force] */
export async function refreshBriefing(force = true) {
  state.archiveDate = null; state.isRefreshing = true; stopBriefingPolling(); renderBriefingView(false);
  try {
    const { resp, data } = await postBriefingJson('/api/briefing/refresh', { force });
    if (resp.status === 409) { showMobileNotice('今日早报正在后台生成中，请稍候'); await fetchAndRenderToday(true); state.isRefreshing = false; return; }
    if (resp.status === 429) { state.isRefreshing = false; showMobileNotice(data.detail || '今日早报 AI 预算已达上限'); await fetchAndRenderToday(true); return; }
    if (!resp.ok) { state.isRefreshing = false; showMobileNotice([data.detail, data.fix].filter(Boolean).join(' · ') || '重刷请求失败'); renderBriefingView(false); return; }
    if (data.already_ready) { state.isRefreshing = false; showMobileNotice('今日早报已就绪'); await fetchAndRenderToday(true); return; }
    showMobileNotice('已开始生成早报，完成后自动更新'); await fetchAndRenderToday(true);
  } catch (err) { state.isRefreshing = false; showMobileNotice('连接服务器失败，无法触发早报生成'); renderBriefingView(false); }
}

/** @param {number} bookId */
export async function toggleBriefingBookWant(bookId) {
  /** @type {any} */ let target = null;
  (state.issue?.slots || []).forEach((/** @type {any} */ s) => (s.payload?.books || []).forEach((/** @type {any} */ b) => { if (Number(b.book_id) === bookId) target = b; }));
  if (!target) return;
  const nextStatus = target.is_want || target.reading_status === 'want' ? 'unread' : 'want';
  try {
    const { resp } = await postBriefingJson(`/api/books/${bookId}/meta`, { reading_status: nextStatus });
    if (!resp.ok) throw new Error('更新失败');
    target.reading_status = nextStatus; target.is_want = nextStatus === 'want';
    renderBriefingView(false);
  } catch (err) { showMobileNotice('更新阅读状态失败'); }
}

/** @param {number} slotIdx @param {'useful' | 'shallow' | 'off_topic'} signal @param {boolean} [submitNote] */
export async function submitBriefingFeedback(slotIdx, signal, submitNote = false) {
  const issue = state.issue;
  const slot = (issue?.slots || []).find((/** @type {any} */ s) => Number(s.slot_index) === slotIdx);
  if (!issue?.brief_date || !slot) return;
  const noteEl = /** @type {HTMLInputElement | null} */ (document.getElementById(`bf-fb-note-${slotIdx}`));
  const rawFb = issue.feedback?.[String(slotIdx)];
  const matchedFb = rawFb && (!rawFb.topic || rawFb.topic === String(slot.topic || '').trim().slice(0, 120)) ? rawFb : null;
  const note = submitNote ? (noteEl?.value.trim() ?? '') : (matchedFb?.note || '');
  state.noteDraftOpen = (signal === 'shallow' || signal === 'off_topic') && !submitNote ? slotIdx : null;
  if (submitNote) state.noteDrafts.delete(slotIdx);
  else if (noteEl) state.noteDrafts.set(slotIdx, noteEl.value);
  try {
    const { resp, data } = await postBriefingJson('/api/briefing/feedback', { brief_date: issue.brief_date, slot_index: slotIdx, topic: slot.topic || '', signal, note });
    if (!resp.ok) throw new Error(data.detail || '保存反馈失败');
    issue.feedback = issue.feedback || {}; issue.feedback[String(slotIdx)] = data.feedback;
    renderBriefingView(false);
  } catch (err) { showMobileNotice(/** @type {Error} */ (err).message); }
}

/** @param {number} slotIdx @param {number} missingIdx */
export async function addBriefingWishlist(slotIdx, missingIdx) {
  const issue = state.issue;
  const slot = (issue?.slots || []).find((/** @type {any} */ s) => Number(s.slot_index) === slotIdx);
  const item = slot?.payload?.missing_books?.[missingIdx];
  const key = `${slotIdx}:${missingIdx}`;
  if (!item || state.busyWish.has(key)) return;
  state.busyWish.add(key); renderBriefingView(false);
  try {
    const { resp, data } = await postBriefingJson('/api/briefing/wishlist', {
      action: 'add', title_en: item.title_en || '', title_zh: item.title_zh || '', author: item.author || '', why: item.why || '',
      brief_date: issue.today || issue.brief_date || '', topic: slot.topic || '', source_feed: slot.payload?.sources?.[0]?.feed_name || '',
    });
    if (!resp.ok) throw new Error(data.detail || '加入心愿单失败');
    const liveSlot = (state.issue?.slots || []).find((/** @type {any} */ s) => Number(s.slot_index) === slotIdx);
    const liveItem = liveSlot?.payload?.missing_books?.[missingIdx];
    if (liveItem) { liveItem.wishlist_status = data.zlib_status; liveItem.exported_to_md = Boolean(data.exported_to_md); }
    if (data.warning) showMobileNotice(data.warning);
  } catch (err) { showMobileNotice(/** @type {Error} */ (err).message); }
  finally { state.busyWish.delete(key); renderBriefingView(false); }
}

/** @param {number} slotIdx */
export async function regroundBriefingSlot(slotIdx) {
  const issue = state.issue, slots = issue?.slots || [];
  if (!issue || state.busyReground.has(slotIdx)) return;
  state.busyReground.add(slotIdx); renderBriefingView(false);
  try {
    const { resp, data } = await postBriefingJson('/api/briefing/reground', { run_id: issue.run_id || null, brief_date: issue.brief_date || '', slot_index: slotIdx });
    if (!resp.ok || !data.slot) { showMobileNotice([data.detail, data.fix].filter(Boolean).join(' · ') || '重新配书失败'); return; }
    const pos = slots.findIndex((/** @type {any} */ s) => Number(s.slot_index) === slotIdx);
    if (pos >= 0) slots[pos] = data.slot;
    if (data.spent_cny != null) issue.spent_cny = data.spent_cny;
    if (data.cap_cny != null) issue.cap_cny = data.cap_cny;
    showMobileNotice('已结合最新馆藏简介重新配书');
  } catch (err) { showMobileNotice('重新配书请求失败'); }
  finally { state.busyReground.delete(slotIdx); renderBriefingView(false); }
}
/** @param {string} anchorKey */
export function toggleBriefingAnchor(anchorKey) {
  if (state.expandedAnchors.has(anchorKey)) state.expandedAnchors.delete(anchorKey); else state.expandedAnchors.add(anchorKey);
  renderBriefingView(false);
}
export async function copyBriefingMarkdown() {
  const issue = state.issue;
  if (!issue?.slots?.length) { showMobileNotice('当前没有可导出的早报内容'); return; }
  const text = buildBriefingMarkdown(issue);
  try { if (navigator.clipboard?.writeText) { await navigator.clipboard.writeText(text); showMobileNotice('已复制早报笔记'); return; } }
  catch (e) { /* Fallback to readOnly textarea for non-HTTPS origins. */ }
  const ta = document.createElement('textarea');
  try {
    ta.value = text; ta.readOnly = true; ta.style.cssText = 'position:fixed;left:-9999px;top:0;';
    document.body.appendChild(ta); ta.focus?.(); ta.select(); ta.setSelectionRange?.(0, text.length);
    if (!document.execCommand('copy')) throw new Error('copy_failed');
    showMobileNotice('已复制早报笔记');
  } catch (e) { showMobileNotice('复制失败，请手动选中复制'); } finally { ta.remove?.(); }
}

/** @param {boolean} [isPoll] */
export function renderBriefingView(isPoll = false) {
  const root = document.getElementById('view-briefing');
  if (!root) return;
  ensureWorkbenchShell(root);
  const issue = state.issue, slots = issue?.slots || [];
  const isRunning = !state.archiveDate && (state.isRefreshing || issue?.latest_run?.status === 'running');
  const isCapped = issue?.cap_cny != null && Number(issue?.spent_cny || 0) >= Number(issue.cap_cny);
  const dStr = issue?.brief_date || issue?.today || new Date().toISOString().slice(0, 10);
  const wd = WEEKDAYS_ZH[new Date(`${dStr}T12:00:00`).getDay()] || '';
  const syncRunning = Boolean(issue?.wishlist_sync?.running);
  const navEl = document.getElementById('bf-nav-slot');
  if (navEl) navEl.innerHTML = buildNavRailHtml(issue, state);
  const centerEl = document.getElementById('bf-center-slot');
  const activeId = document.activeElement?.id || '';
  centerEl?.querySelectorAll?.('input[id^="bf-fb-note-"]').forEach((/** @type {any} */ el) => {
    const s = Number(String(el.id).replace('bf-fb-note-', ''));
    if (Number.isInteger(s)) state.noteDrafts.set(s, el.value);
  });
  if (centerEl && !(isPoll && activeId.startsWith('bf-fb-note-'))) {
    centerEl.innerHTML = buildCenterHtml(issue, state, isRunning, isCapped, dStr, wd);
  }
  const railEl = document.getElementById('bf-detail-rail'), backEl = document.getElementById('bf-backdrop');
  if (railEl) railEl.classList.toggle('is-closed-mobile', !state.drawerOpen);
  if (backEl) backEl.classList.toggle('is-open', state.drawerOpen);
  const tabsEl = document.getElementById('bf-rail-tabs'), dosEl = document.getElementById('bf-dossier-body'), panEl = document.getElementById('briefing-panel-slot');
  if (tabsEl) tabsEl.innerHTML = `<button type="button" class="bf-rail-tab${state.railTab === 'dossier' ? ' active' : ''}" onclick="switchBriefingRailTab('dossier')">关联藏书卷宗</button><button type="button" class="bf-rail-tab${state.railTab === 'panel' ? ' active' : ''}" onclick="switchBriefingRailTab('panel')">历史与源设置</button><button type="button" class="btn bf-drawer-close" style="padding:4px 8px;font-size:12px;" onclick="toggleBriefingDrawer(false)">✕</button>`;
  if (dosEl) { dosEl.style.display = state.railTab === 'panel' ? 'none' : ''; if (state.railTab !== 'panel') dosEl.innerHTML = buildDossierBodyHtml(issue, state.activeSlotIdx, syncRunning, state); }
  if (panEl) {
    panEl.style.display = state.railTab === 'panel' ? '' : 'none';
    const panelKey = String(state.archiveDate || issue?.brief_date || 'today');
    if (state.railTab === 'panel' && (panelLoadedKey !== panelKey || !panEl.children.length)) {
      panelLoadedKey = panelKey;
      renderBriefingPanel(state.archiveDate || issue?.brief_date || null, 'briefing-panel-slot');
    }
  }
  const statusEl = document.getElementById('bf-status-bar');
  if (statusEl) statusEl.innerHTML = `<span>第 ${escapeHtml(dStr)} 期 · 私有书房早报引擎</span><span>已读 ${state.readSlots.size} / ${slots.length} · 1px 刻度秩序</span>`;
}

/** @param {number} bookId */
export function openBriefingBook(bookId) { /** @type {any} */ (window).openBookModal(bookId); }

/** @param {number} slotIdx */
export function openBriefingDossier(slotIdx) {
  state.activeSlotIdx = slotIdx; state.railTab = 'dossier'; state.drawerOpen = true; renderBriefingView(false);
  const rail = document.getElementById('bf-detail-rail');
  if (rail) rail.scrollTop = 0;
  animateOrient(document.getElementById('bf-dossier-body'));
}
