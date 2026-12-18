// Side drawer / mobile bottom-sheet panel for Daily Briefing settings (archives, feeds, memory).
import { escapeHtml, showMobileNotice } from './utils.js';
import { domainBadgeHtml } from './briefing_view.js';
export { buildBannersHtml, buildBriefingMarkdown, buildDossierBodyHtml, buildMissingControlHtml } from './briefing_view.js';

/** @type {{ onSelectDate?: (dateStr: string) => void, onBackToday?: () => void, onReconciled?: () => void }} */
const panelHost = {};
/** @type {string | null} */
let currentPanelDate = null;
let panelSeq = 0;
let panelBusy = false;

/** Registers host callbacks from briefing.js without creating a circular module import.
 * @param {{ onSelectDate?: (dateStr: string) => void, onBackToday?: () => void, onReconciled?: () => void }} callbacks */
export function registerBriefingHost(callbacks) {
  Object.assign(panelHost, callbacks);
}

/** @param {Response} resp */
async function readApiJson(resp) {
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    const msg = [data.title, data.detail, data.fix].filter(Boolean).join(' · ') || `请求失败 (${resp.status})`;
    throw new Error(msg);
  }
  return data;
}

/** @param {string[]} dates @param {string | null} activeDate */
function archiveBlockHtml(dates, activeDate) {
  const safeDates = dates.filter(d => /^\d{4}-\d{2}-\d{2}$/.test(String(d)));
  const buttons = safeDates.length
    ? safeDates.slice(0, 30).map(d => `<button type="button" class="chip${d === activeDate ? ' active' : ''}" onclick="briefingSelectArchive('${d}')">${d}</button>`).join('')
    : '<span style="font-size:12px;color:var(--text-dim);">暂无历史存档</span>';
  return `<div class="briefing-panel-block">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
      <strong style="font-size:14px;">历史归档</strong>
      <button type="button" class="btn" style="padding:3px 10px;font-size:12px;" onclick="briefingBackToday()">回到今日</button>
    </div>
    <div style="display:flex;flex-wrap:wrap;gap:6px;">${buttons}</div>
  </div>`;
}

/** @param {any} feed @param {boolean} proxyConfigured */
function feedFailureHtml(feed, proxyConfigured) {
  const fails = Number(feed.consecutive_failures || 0);
  if (fails < 3 && !feed.last_error) return '';
  const color = fails >= 3 ? 'var(--rose)' : 'var(--text-dim)';
  const proxyTip = fails >= 3 && !proxyConfigured
    ? ' · 若海外源超时，请在 local/config.json 配置 briefing_proxy 后重启/重刷' : '';
  const err = feed.last_error ? ` (${feed.last_error})` : '';
  return `<div style="font-size:12px;color:${color};margin-top:4px;overflow-wrap:anywhere;">连续失败 ${fails} 次${escapeHtml(err)}${escapeHtml(proxyTip)}</div>`;
}

/** @param {any} feed @param {boolean} proxyConfigured */
function feedRowHtml(feed, proxyConfigured) {
  const domBadge = domainBadgeHtml(feed);
  const builtinTag = feed.is_builtin ? '<span class="badge-pill" style="font-size:11px;">内置</span>' : '';
  const delBtn = feed.is_builtin
    ? '' : `<button type="button" class="btn" style="padding:2px 8px;font-size:12px;color:var(--rose);" onclick="briefingDeleteFeed(${Number(feed.id)})">删除</button>`;
  const toggleLabel = feed.is_enabled ? '停用' : '启用';
  return `<div class="briefing-feed-item">
    <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
      <div style="min-width:0;flex:1;">
        <div style="font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(feed.name)} ${builtinTag}</div>
        <div style="font-size:11px;color:var(--text-dim);display:flex;align-items:center;gap:6px;margin-top:2px;">${domBadge}<span>${escapeHtml(feed.category || '未分类')}</span></div>
      </div>
      <div style="display:flex;gap:4px;flex:none;">
        <button type="button" class="btn" style="padding:2px 8px;font-size:12px;" onclick="briefingToggleFeed(${Number(feed.id)}, ${feed.is_enabled ? 'false' : 'true'})">${toggleLabel}</button>
        ${delBtn}
      </div>
    </div>
    ${feedFailureHtml(feed, proxyConfigured)}
  </div>`;
}

/** @param {any[]} feeds @param {boolean} proxyConfigured */
function feedsBlockHtml(feeds, proxyConfigured) {
  const proxyText = proxyConfigured
    ? '已配置 briefing_proxy（local/config.json 或环境变量生效）'
    : '直连模式（若需抓取受限海外源，请在 local/config.json 配置 briefing_proxy）';
  const domCounts = new Map();
  feeds.filter(f => f.is_enabled).forEach(f => {
    const d = f.domain || (f.pool === 'public' ? '时政宏观' : 'AI工程科技');
    domCounts.set(d, (domCounts.get(d) || 0) + 1);
  });
  const statsHtml = ['时政宏观', 'AI工程科技', '商业战略', '科学心理', '人文历史艺术']
    .map(d => `${domainBadgeHtml({ domain: d })} <span style="font-size:11px;color:var(--text-dim);margin-right:4px;">${domCounts.get(d) || 0}</span>`)
    .join('');
  return `<div class="briefing-panel-block">
    <strong style="font-size:14px;display:block;margin-bottom:4px;">五维信息源（共 ${feeds.length} 个）</strong>
    <div class="bf-domain-stats">${statsHtml}</div>
    <div style="font-size:12px;color:var(--text-dim);margin-bottom:10px;">${escapeHtml(proxyText)}</div>
    <div style="max-height:240px;overflow-y:auto;margin-bottom:10px;">
      ${feeds.map(f => feedRowHtml(f, proxyConfigured)).join('')}
    </div>
    <form onsubmit="briefingAddFeed(event)" style="display:flex;flex-direction:column;gap:6px;">
      <input id="bf-feed-name" type="text" placeholder="源名称（如 Psyche）" required style="padding:6px 8px;border-radius:6px;border:1px solid var(--border);background:var(--bg);color:var(--text);font-size:13px;" />
      <input id="bf-feed-url" type="url" placeholder="https://example.com/rss.xml" required style="padding:6px 8px;border-radius:6px;border:1px solid var(--border);background:var(--bg);color:var(--text);font-size:13px;" />
      <div style="display:flex;gap:6px;">
        <select id="bf-feed-pool" class="select-sm" style="flex:1;">
          <option value="public">时政宏观池</option>
          <option value="interest">多元深度池</option>
        </select>
        <input id="bf-feed-cat" type="text" placeholder="分类（如 商业战略/科学心理/人文历史艺术）" style="flex:1;min-width:0;padding:6px 8px;border-radius:6px;border:1px solid var(--border);background:var(--bg);color:var(--text);font-size:13px;" />
      </div>
      <button type="submit" class="btn btn-primary" style="font-size:13px;">添加 RSS 源</button>
    </form>
  </div>`;
}

/** @param {any} memory */
function memoryBlockHtml(memory) {
  const m = memory || {};
  const sourceLabel = m.active_source === 'manual' ? '当前生效：手动覆盖' : '当前生效：近 30 天自动蒸馏';
  const summaryText = m.summary_text || '暂无自动蒸馏记忆，将在下次生成后更新。';
  return `<div class="briefing-panel-block">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
      <strong style="font-size:14px;">AI 长期记忆</strong>
      <span style="font-size:11px;color:var(--accent-text);">${escapeHtml(sourceLabel)}</span>
    </div>
    <div style="font-size:12px;color:var(--text-muted);background:var(--ground);padding:8px;border-radius:6px;margin-bottom:8px;white-space:pre-wrap;">${escapeHtml(summaryText)}</div>
    <textarea id="bf-memory-override" rows="3" placeholder="手动覆盖关注指令（留空则遵循自动记忆）" style="width:100%;padding:8px;border-radius:6px;border:1px solid var(--border);background:var(--bg);color:var(--text);font-size:13px;">${escapeHtml(m.manual_override || '')}</textarea>
    <div style="display:flex;flex-wrap:wrap;gap:6px;margin-top:8px;">
      <button type="button" class="btn btn-primary" style="font-size:12px;" onclick="briefingSaveMemory()">保存覆盖</button>
      <button type="button" class="btn" style="font-size:12px;" onclick="briefingResetMemory('override')">恢复自动记忆</button>
      <button type="button" class="btn" style="font-size:12px;color:var(--rose);" onclick="briefingResetMemory('all')">清空全部记忆</button>
    </div>
  </div>
  <div class="briefing-panel-block">
    <strong style="font-size:14px;display:block;margin-bottom:4px;">缺书与书单校准</strong>
    <div style="font-size:12px;color:var(--text-dim);margin-bottom:8px;">扫描全部历史早报心愿单，将已入库书目同步标为「已入库」并更新待下载书单备注。</div>
    <button type="button" class="btn" style="font-size:12px;" onclick="briefingReconcileWishlist()">校准心愿单入库状态</button>
  </div>`;
}

/** Loads archive dates, RSS feeds, and memory into `#briefing-panel-slot` (or fallback drawer).
 * @param {string | null} activeDate @param {string} [targetId] */
export async function renderBriefingPanel(activeDate, targetId = 'briefing-panel-slot') {
  currentPanelDate = activeDate;
  const seq = ++panelSeq;
  const container = document.getElementById(targetId);
  if (!container) return;
  container.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;">
    <strong style="font-size:14px;">源配置与记忆</strong>
    <button type="button" class="btn" style="padding:3px 10px;font-size:12px;" onclick="toggleBriefingDrawer(false)">返回卷宗</button>
  </div><div id="briefing-panel-body" style="color:var(--text-muted);font-size:13px;">正在加载设置…</div>`;
  try {
    const [arch, feeds, mem] = await Promise.all([
      fetch('/api/briefing/archive').then(readApiJson),
      fetch('/api/briefing/feeds').then(readApiJson),
      fetch('/api/briefing/memory').then(readApiJson),
    ]);
    if (seq !== panelSeq) return;
    const body = document.getElementById('briefing-panel-body');
    if (!body) return;
    body.innerHTML = archiveBlockHtml(arch.available_dates || [], activeDate)
      + feedsBlockHtml(feeds.feeds || [], Boolean(feeds.proxy_configured))
      + memoryBlockHtml(mem.memory);
  } catch (err) {
    if (seq !== panelSeq) return;
    const body = document.getElementById('briefing-panel-body');
    if (body) body.innerHTML = `<div style="color:var(--rose);">${escapeHtml(/** @type {Error} */ (err).message)}</div>`;
  }
}

/** @param {string} dateStr */
export function briefingSelectArchive(dateStr) {
  if (panelHost.onSelectDate) panelHost.onSelectDate(dateStr);
}

export function briefingBackToday() {
  if (panelHost.onBackToday) panelHost.onBackToday();
}

/** @param {SubmitEvent} event */
export async function briefingAddFeed(event) {
  event.preventDefault();
  if (panelBusy) return;
  const nameEl = /** @type {HTMLInputElement | null} */ (document.getElementById('bf-feed-name'));
  const urlEl = /** @type {HTMLInputElement | null} */ (document.getElementById('bf-feed-url'));
  const poolEl = /** @type {HTMLSelectElement | null} */ (document.getElementById('bf-feed-pool'));
  const catEl = /** @type {HTMLInputElement | null} */ (document.getElementById('bf-feed-cat'));
  if (!nameEl || !urlEl || !poolEl || !catEl) return;
  panelBusy = true;
  try {
    await readApiJson(await fetch('/api/briefing/feeds', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'add', name: nameEl.value, url: urlEl.value, pool: poolEl.value, category: catEl.value }),
    }));
    showMobileNotice('已保存，将在下次生成或重刷时纳入抓取');
    await renderBriefingPanel(currentPanelDate);
  } catch (err) {
    showMobileNotice(/** @type {Error} */ (err).message);
  } finally { panelBusy = false; }
}

/** @param {number} feedId @param {boolean} isEnabled */
export async function briefingToggleFeed(feedId, isEnabled) {
  try {
    await readApiJson(await fetch('/api/briefing/feeds', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'toggle', id: feedId, is_enabled: isEnabled }),
    }));
    await renderBriefingPanel(currentPanelDate);
  } catch (err) {
    showMobileNotice(/** @type {Error} */ (err).message);
  }
}

/** @param {number} feedId */
export async function briefingDeleteFeed(feedId) {
  if (!confirm('确认删除这条自定义 RSS 源？')) return;
  try {
    await readApiJson(await fetch('/api/briefing/feeds', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'delete', id: feedId }),
    }));
    showMobileNotice('已删除 RSS 源');
    await renderBriefingPanel(currentPanelDate);
  } catch (err) {
    showMobileNotice(/** @type {Error} */ (err).message);
  }
}

export async function briefingSaveMemory() {
  if (panelBusy) return;
  const input = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('bf-memory-override'));
  if (!input) return;
  panelBusy = true;
  try {
    await readApiJson(await fetch('/api/briefing/memory', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'save', manual_override: input.value }),
    }));
    showMobileNotice('已保存记忆覆盖，下次生成早报生效');
    await renderBriefingPanel(currentPanelDate);
  } catch (err) {
    showMobileNotice(/** @type {Error} */ (err).message);
  } finally { panelBusy = false; }
}

/** @param {'override' | 'all'} scope */
export async function briefingResetMemory(scope) {
  const msg = scope === 'all' ? '确认清空全部自动与手动记忆？（将在下次生成时重新蒸馏）' : '确认清除手动覆盖并立即按近 30 天记录恢复自动记忆？';
  if (!confirm(msg)) return;
  try {
    await readApiJson(await fetch('/api/briefing/memory', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'reset', scope }),
    }));
    showMobileNotice(scope === 'all' ? '已清空全部记忆，下次生成时重新蒸馏' : '已恢复自动记忆');
    await renderBriefingPanel(currentPanelDate);
  } catch (err) {
    showMobileNotice(/** @type {Error} */ (err).message);
  }
}

export async function briefingReconcileWishlist() {
  if (panelBusy) return;
  panelBusy = true;
  try {
    const res = await readApiJson(await fetch('/api/briefing/wishlist', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action: 'reconcile' }),
    }));
    showMobileNotice(`已核对 ${res.checked || 0} 条：新增入库 ${res.acquired || 0} 本，更新书单 ${res.md_updated || 0} 行`);
    if (res.acquired > 0 && panelHost.onReconciled) panelHost.onReconciled();
  } catch (err) { showMobileNotice(/** @type {Error} */ (err).message); }
  finally { panelBusy = false; }
}

