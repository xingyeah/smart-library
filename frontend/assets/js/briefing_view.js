// Pure HTML/Markdown formatters and URL sanitizer for Daily Briefing.
import { bookCoverImgHtml, escapeHtml } from './utils.js';

const FEEDBACK_CHOICES = /** @type {const} */ ([['useful', '有启发'], ['shallow', '太浅了'], ['off_topic', '偏题了']]);
const DOMAIN_CLASS = /** @type {Record<string, string>} */ ({
  '时政宏观': 'dom-politics',
  'AI工程科技': 'dom-tech',
  '商业战略': 'dom-biz',
  '科学心理': 'dom-science',
  '人文历史艺术': 'dom-humanities',
});

/** @param {any} slotOrItem @returns {string} */
export function domainBadgeHtml(slotOrItem) {
  const rawDom = String(slotOrItem?.payload?.domain || slotOrItem?.domain || '').trim();
  const label = rawDom || (slotOrItem?.slot_type === 'public' ? '时政宏观' : 'AI工程科技');
  const cls = DOMAIN_CLASS[label] || (slotOrItem?.slot_type === 'public' ? 'dom-politics' : 'dom-tech');
  return `<span class="bf-pool-tag ${cls}">${escapeHtml(label)}</span>`;
}

/** @param {any} raw @returns {string} */
export function zhTitle(raw) {
  const s = String(raw || '').trim();
  const stripped = s.replace(/\s*[（(][A-Za-z0-9\s,.:;'’"“”\-–—&/!?+#]+?[)）]\s*$/, '').trim();
  return /[\u4e00-\u9fff]/.test(stripped) ? stripped : s;
}

/** @param {any} raw @returns {string} */
function zhOnly(raw) {
  const s = String(raw || '').trim();
  return /[\u4e00-\u9fff]/.test(s) ? s : '';
}

/** @param {any} rawUrl @returns {{ href: string, host: string } | null} */
export function safeHref(rawUrl) {
  if (!rawUrl) return null;
  const raw = String(rawUrl).trim();
  if (!raw || raw.startsWith('//')) return null;
  try {
    const parsed = new URL(raw, window.location.origin);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return null;
    if (parsed.username || parsed.password) return null;
    return { href: parsed.href, host: parsed.hostname.replace(/^www\./, '') };
  } catch (e) { return null; }
}

/** @param {any} item @param {number} slotIdx @param {number} mIdx @param {boolean} syncRunning @param {Set<string>} busyWish */
export function buildMissingControlHtml(item, slotIdx, mIdx, syncRunning, busyWish) {
  const sIdx = Number(slotIdx), mI = Number(mIdx);
  const titleZh = String(item.title_zh || '').trim();
  const titleEn = String(item.title_en || '').trim();
  const title = titleZh
    ? (titleEn && titleEn.toLowerCase() !== titleZh.toLowerCase() ? `${titleZh} (${titleEn})` : titleZh)
    : (titleEn || '未知书目');
  const key = `${sIdx}:${mI}`;
  let act = `<button type="button" class="btn" style="font-size:12px;" ${busyWish.has(key) ? 'disabled' : ''} onclick="event.stopPropagation(); addBriefingWishlist(${sIdx}, ${mI})">${busyWish.has(key) ? '核验中…' : '+ 加入心愿单并核验'}</button>`;
  if (item.wishlist_status === 'acquired') {
    act = item.matched_book_id
      ? `<button type="button" class="tag-want is-set" onclick="event.stopPropagation(); openBriefingBook(${Number(item.matched_book_id)})">✓ 已入库 · 打开 ›</button>`
      : '<span class="tag-want is-set">✓ 已入库</span>';
  } else if (item.wishlist_status === 'verified' || item.wishlist_status === 'cli_unavailable') {
    const lbl = item.exported_to_md ? '已写入待下载书单' : '已加入心愿单';
    act = `<span style="font-size:12px;color:var(--text-muted);">${lbl}</span>`;
  } else if (item.wishlist_status === 'zh_local_only') {
    act = '<span style="font-size:12px;color:var(--text-muted);">已记入心愿单（仅中文，暂不自动拉取）</span>';
  } else if (item.wishlist_status === 'not_found') {
    act = '<span style="font-size:12px;color:var(--text-dim);">Z-Lib 暂未收录（已记录）</span>';
  }
  return `<div class="bf-wishlist-box" onclick="event.stopPropagation()"><div><strong>${escapeHtml(title)}</strong>${item.author ? ` · ${escapeHtml(item.author)}` : ''}</div>${item.why ? `<div class="res-why">${escapeHtml(item.why)}</div>` : ''}<div class="res-actions">${act}</div></div>`;
}

/** @param {any} issue @param {number} activeSlotIdx @param {boolean} syncRunning @param {{ expandedAnchors: Set<string>, busyWish: Set<string>, busyReground?: Set<number> }} ctx */
export function buildDossierBodyHtml(issue, activeSlotIdx, syncRunning, ctx) {
  const slots = issue?.slots || [];
  const slot = slots.find((/** @type {any} */ s) => Number(s.slot_index) === activeSlotIdx) || slots[0];
  if (!slot) return '<div style="font-size:13px;color:var(--text-dim);">生成早报后，点击任意导读条目即可在此展开关联书籍卷宗与原文证据。</div>';
  const slotIdx = Number(slot.slot_index);
  const p = slot.payload || {};
  const books = p.books || [];
  const isRegrounding = Boolean(ctx.busyReground?.has?.(slotIdx));
  const slotTag = p.slot_status === 'empty_pool'
    ? `<div class="bf-dossier-slot-tag">当前联动 · §0${slotIdx + 1} · ${escapeHtml(slot.topic || '')}</div>`
    : `<div class="bf-dossier-slot-bar"><span class="bf-dossier-slot-tag">当前联动 · §0${slotIdx + 1} · ${escapeHtml(slot.topic || '')}</span><button type="button" class="btn bf-reground-btn" ${isRegrounding ? 'disabled' : ''} onclick="event.stopPropagation(); regroundBriefingSlot(${slotIdx})">${isRegrounding ? '配书中…' : '重新配书'}</button></div>`;
  const missingHtml = (p.missing_books || []).map((/** @type {any} */ m, /** @type {number} */ mi) => buildMissingControlHtml(m, slotIdx, mi, syncRunning, ctx.busyWish)).join('');
  if (!books.length && !missingHtml) return `${slotTag}<div style="font-size:13px;color:var(--text-dim);">当前专题《${escapeHtml(slot.topic || '')}》暂无馆藏关联书目。</div>`;
  const booksHtml = books.map((/** @type {any} */ b, /** @type {number} */ bi) => {
    const key = `d:${slotIdx}:${Number(bi)}`;
    const exp = ctx.expandedAnchors.has(key);
    const isWant = Boolean(b.is_want) || b.reading_status === 'want';
    if (Number(b.is_deleted) === 1) return `<div class="bf-anchor-box">《${escapeHtml(zhTitle(b.title || ''))}》— 该书已从书库移除</div>`;
    const chHint = zhOnly(b.chapter_hint);
    const anchorB = zhOnly(b.book_anchor);
    const anchorS = zhOnly(b.source_anchor);
    const anchorJoined = [anchorB, anchorS ? `来源：${anchorS}` : ''].filter(Boolean).join(' ｜ ');
    return `<div style="display:flex;flex-direction:column;gap:10px;padding-bottom:12px;border-bottom:1px solid var(--border-soft, var(--border));">
      <div class="dossier-head"><div class="bf-cover-thumb">${b.cover_path ? bookCoverImgHtml(b) : escapeHtml(zhTitle(b.title || '').slice(0, 14))}</div>
        <div style="min-width:0;flex:1;"><h4 class="dossier-title">《${escapeHtml(zhTitle(b.title || ''))}》</h4>
          <div class="dossier-author">${escapeHtml(b.author || '')}${b.role ? ` · ${escapeHtml(b.role)}` : ''}${b.summary_updated ? ' <span class="bf-updated-pill">馆藏简介已更新</span>' : ''}</div>
          ${chHint ? `<div style="font-size:12px;color:var(--accent-text);margin-top:4px;">${escapeHtml(chHint)}</div>` : ''}</div></div>
      ${b.why ? `<p class="dossier-note">${escapeHtml(b.why)}</p>` : ''}
      ${b.summary_updated ? `<details class="bf-live-summary"><summary>查看最新馆藏简介</summary><p>${escapeHtml(b.live_summary || '（暂无简介文本）')}</p></details>` : ''}
      ${anchorJoined ? `<div class="bf-anchor-box"><div class="bf-anchor-text${exp ? '' : ' is-clamped'}">${escapeHtml(anchorJoined)}</div><button type="button" class="tonight-link" style="font-size:12px;padding:2px 0;" onclick="toggleBriefingAnchor('${escapeHtml(key)}')">${exp ? '收起原文证据' : '展开原文证据'}</button></div>` : ''}
      <div class="res-actions"><button type="button" class="btn btn-primary" style="flex:1;font-size:13px;" onclick="openBriefingBook(${Number(b.book_id)})">打开书库详情</button><button type="button" class="btn" style="font-size:13px;" onclick="toggleBriefingBookWant(${Number(b.book_id)})">${isWant ? '✓ 已在想读' : '+ 想读'}</button></div>
    </div>`;
  }).join('');
  return `${slotTag}${booksHtml}${missingHtml}`;
}

/** @param {any} issue */
export function buildBriefingMarkdown(issue) {
  const lines = [`# 每日思想早报 (${issue.brief_date || issue.today || ''})`, ''];
  (issue.slots || []).forEach((/** @type {any} */ s, /** @type {number} */ idx) => {
    const p = s.payload || {};
    lines.push(`## ${idx + 1}. ${s.topic || '专题'}`);
    if (p.phenomenon) lines.push(`- **现象**：${p.phenomenon}`);
    if (p.mechanism) lines.push(`- **机制**：${p.mechanism}`);
    (p.perspectives || []).forEach((/** @type {any} */ v) => lines.push(`  - ${v}`));
    if (p.open_question) lines.push(`> 开放问题：${p.open_question}`);
    (p.books || []).forEach((/** @type {any} */ b) => lines.push(`- 关联馆藏：《${b.title || b.book_id}》(${b.role || ''}) — ${b.why || ''}`));
    lines.push('');
  });
  return lines.join('\n');
}

/** @param {any} issue @param {string | null} archiveDate */
export function buildBannersHtml(issue, archiveDate) {
  if (!issue) return '';
  const list = [];
  const run = issue.latest_run;
  const isCapped = issue.cap_cny != null && Number(issue.spent_cny || 0) >= Number(issue.cap_cny);
  if (run?.status === 'running' && !archiveDate) list.push('<div class="bf-banner is-info"><span>正在后台合成今日早报，下方保留上一期内容供阅读</span></div>');
  if (issue.is_fallback && issue.fallback_from) list.push(`<div class="bf-banner is-amber"><span>今日早报尚未生成，当前显示 ${escapeHtml(issue.fallback_from)} 存档（反馈将记入 ${escapeHtml(issue.fallback_from)}）</span></div>`);
  if (archiveDate && issue.brief_date) list.push(`<div class="bf-banner is-info"><span>正在查看历史存档 ${escapeHtml(issue.brief_date)}</span><button type="button" class="btn" onclick="briefingBackToday()">回到今日</button></div>`);
  if (run && (run.status === 'failed' || run.status === 'lease_expired')) {
    const txt = run.status === 'lease_expired' ? '上次生成超时未完成（租约已过期）' : `今日生成失败：${run.degraded_reason || '请检查网络或配置'}`;
    list.push(`<div class="bf-banner is-rose"><span>${escapeHtml(txt)}</span><button type="button" class="btn btn-primary" onclick="refreshBriefing(true)">重试</button></div>`);
  } else if (run?.status === 'cap_reached' || isCapped) {
    list.push(`<div class="bf-banner is-amber"><span>今日早报 AI 预算已达上限（¥${Number(issue.cap_cny || 0).toFixed(2)}）</span></div>`);
  }
  if (issue.wishlist_sync?.last_error && !issue.wishlist_sync?.running) list.push(`<div class="bf-banner is-rose"><span>上次心愿单同步异常：${escapeHtml(issue.wishlist_sync.last_error)}</span></div>`);
  return list.join('');
}

/** @param {any} slot @param {boolean} syncRunning @param {Set<string>} busyWish */
export function buildResonanceColHtml(slot, syncRunning, busyWish) {
  const slotIdx = Number(slot.slot_index), p = slot.payload || {};
  const books = p.books || [], missing = p.missing_books || [], primary = books[0];
  if (primary) {
    const others = books.slice(1).filter((/** @type {any} */ b) => Number(b.is_deleted) !== 1);
    const moreLinks = others.map((/** @type {any} */ b) =>
      `<button type="button" class="res-book-alt" onclick="event.stopPropagation(); selectBriefingSlot(${slotIdx}); openBriefingBook(${Number(b.book_id)})">↳ 《${escapeHtml(zhTitle(b.title || ''))}》 ›</button>`
    ).join('');
    const totalRelated = books.length + missing.length;
    const dossierBtn = totalRelated > 1
      ? `<button type="button" class="btn bf-dossier-btn" onclick="event.stopPropagation(); openBriefingDossier(${slotIdx})">卷宗全部 (${books.length}本${missing.length ? `·${missing.length}缺` : ''}) ›</button>`
      : '';
    if (Number(primary.is_deleted) === 1) {
      return `<div class="resonance-col"><span class="res-label">↳ 馆藏引用失效</span><span class="res-book" style="color:var(--text-dim);">${escapeHtml(zhTitle(primary.title || '已移除书籍'))}</span><span class="res-why">该书已从书库移除</span>${moreLinks ? `<div class="res-more-books">${moreLinks}</div>` : ''}${dossierBtn ? `<div class="res-actions">${dossierBtn}</div>` : ''}</div>`;
    }
    const isWant = Boolean(primary.is_want) || primary.reading_status === 'want';
    const primCh = zhOnly(primary.chapter_hint);
    return `<div class="resonance-col">
      <span class="res-label">↳ 馆藏共鸣${primCh ? ` · ${escapeHtml(primCh.slice(0, 26))}` : (primary.role ? ` · ${escapeHtml(primary.role)}` : '')}</span>
      <button type="button" class="res-book" onclick="event.stopPropagation(); selectBriefingSlot(${slotIdx}); openBriefingBook(${Number(primary.book_id)})">《${escapeHtml(zhTitle(primary.title || ''))}》</button>
      <span class="res-why">${escapeHtml((primary.why || '').slice(0, 76))}</span>
      <div class="res-actions">
        <button type="button" class="tag-want${isWant ? ' is-set' : ''}" onclick="event.stopPropagation(); toggleBriefingBookWant(${Number(primary.book_id)})">${isWant ? '✓ 已在想读' : '+ 想读'}</button>
        ${dossierBtn}
      </div>${moreLinks ? `<div class="res-more-books">${moreLinks}</div>` : ''}</div>`;
  }
  const miss = missing[0];
  if (miss) {
    const extraMiss = missing.slice(1).map((/** @type {any} */ m) => {
      const zh = String(m.title_zh || '').trim(), en = String(m.title_en || '').trim();
      const label = zh ? (en && en.toLowerCase() !== zh.toLowerCase() ? `${zh} (${en})` : zh) : (en || '未知书目');
      return `<button type="button" class="res-book-alt" onclick="event.stopPropagation(); openBriefingDossier(${slotIdx})">↳ 《${escapeHtml(label)}》 ›</button>`;
    }).join('');
    const missDossier = missing.length > 1
      ? `<div class="res-actions"><button type="button" class="btn bf-dossier-btn" onclick="event.stopPropagation(); openBriefingDossier(${slotIdx})">卷宗全部 (${missing.length}缺) ›</button></div>`
      : '';
    return `<div class="resonance-col"><span class="res-label">↳ 馆藏暂缺 · 心愿单</span>${buildMissingControlHtml(miss, slotIdx, 0, syncRunning, busyWish)}${extraMiss ? `<div class="res-more-books">${extraMiss}</div>` : ''}${missDossier}</div>`;
  }
  return '<div class="resonance-col"><span class="res-label">↳ 馆藏匹配</span><span class="res-why">当前馆藏暂无高置信度直连书目</span></div>';
}

/** @param {any[]} sources */
function buildDeduplicatedSourcesHtml(sources) {
  const groups = new Map();
  for (const src of sources || []) {
    const safe = safeHref(src?.url), name = String(src?.feed_name || '').trim();
    const key = safe ? `${safe.host}|${name}` : `plain|${name || '来源'}`;
    const prev = groups.get(key);
    if (prev) { prev.count += 1; continue; }
    const label = safe ? `${safe.host}${name ? ` · ${name}` : ''}` : (name || '来源');
    groups.set(key, { href: safe?.href || '', label, count: 1 });
  }
  return Array.from(groups.values()).map(({ href, label, count }) => {
    const text = count > 1 ? `${label} (${count}篇)` : label;
    return href
      ? `<a href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer" onclick="event.stopPropagation()">${escapeHtml(text)} ↗</a>`
      : `<span>${escapeHtml(text)}</span>`;
  }).join('');
}

/** @param {any} slot @param {any} feedback @param {boolean} syncRunning @param {{ activeSlotIdx: number, readSlots: Set<number>, noteDraftOpen: number | null, noteDrafts?: Map<number, string>, busyWish: Set<string>, busyReground?: Set<number> }} st @param {boolean} [isLead=false] */
export function buildLedgerRowHtml(slot, feedback, syncRunning, st, isLead = false) {
  const idx = Number(slot.slot_index), p = slot.payload || {}, isActive = idx === st.activeSlotIdx, isRead = st.readSlots.has(idx);
  const tag = isLead ? 'h1' : 'h2', roleCls = isLead ? ' is-lead' : ' is-digest';
  const poolBadge = domainBadgeHtml(slot);
  const srcHtml = buildDeduplicatedSourcesHtml(p.sources);
  if (p.slot_status === 'empty_pool') {
    return `<article class="ledger-row${roleCls}${isActive ? ' active' : ''}" data-slot="${idx}" onclick="selectBriefingSlot(${idx})"><div><div class="ledger-meta"><span>§0${idx + 1}</span>${poolBadge}</div><${tag} class="ledger-title">${escapeHtml(slot.topic || '暂缺新篇')}</${tag}><p class="ledger-summary">${escapeHtml(p.phenomenon || '')}</p><button type="button" class="btn" onclick="event.stopPropagation(); toggleBriefingDrawer(true)">检查源设置</button></div><div class="resonance-col"><span class="res-label">↳ 空窗保留</span><span class="res-why">${escapeHtml(p.mechanism || '')}</span></div></article>`;
  }
  const rawFb = feedback?.[String(idx)] || null;
  const fb = rawFb && (!rawFb.topic || rawFb.topic === String(slot.topic || '').trim().slice(0, 120)) ? rawFb : null;
  const showNote = st.noteDraftOpen === idx || ((fb?.signal === 'shallow' || fb?.signal === 'off_topic') && Boolean(fb?.note));
  const draftVal = st.noteDrafts?.has?.(idx) ? st.noteDrafts.get(idx) : (fb?.note || '');
  const isRegrounding = Boolean(st.busyReground?.has?.(idx));
  return `<article class="ledger-row${roleCls}${isActive ? ' active' : ''}${isRead ? ' is-read' : ''}" data-slot="${idx}" onclick="selectBriefingSlot(${idx})"><div>
      <div class="ledger-meta"><span>§0${idx + 1}</span>${srcHtml}${poolBadge}</div>
      <${tag} class="ledger-title">${escapeHtml(slot.topic || '')}</${tag}><p class="ledger-summary">${escapeHtml(p.phenomenon || '')}</p>
      <details class="bf-fold-details" ${isLead || isActive ? 'open' : ''}><summary onclick="event.stopPropagation()">机制拆解 · ${(p.perspectives || []).length} 条视角 · 开放问题</summary><div class="bf-fold-body">
        ${p.mechanism ? `<p style="margin-bottom:6px;">${escapeHtml(p.mechanism)}</p>` : ''}${(p.perspectives || []).length ? `<ul>${p.perspectives.map((/** @type {any} */ v) => `<li>${escapeHtml(v)}</li>`).join('')}</ul>` : ''}${p.open_question ? `<blockquote class="bf-question">${escapeHtml(p.open_question)}</blockquote>` : ''}
      </div></details>
      <div class="bf-row-foot" onclick="event.stopPropagation()">
        ${FEEDBACK_CHOICES.map(([sig, lbl]) => `<button type="button" class="chip bf-fb-btn${fb?.signal === sig ? ' active' : ''}" onclick="submitBriefingFeedback(${idx}, '${sig}')">${lbl}</button>`).join('')}
        <button type="button" class="chip bf-fb-btn" onclick="toggleBriefingRead(${idx})">${isRead ? '取消已读' : '标记已读'}</button>
        <button type="button" class="chip bf-fb-btn bf-reground-btn" ${isRegrounding ? 'disabled' : ''} onclick="regroundBriefingSlot(${idx})">${isRegrounding ? '配书中…' : '重新配书'}</button>
        ${showNote ? `<div class="bf-fb-note-row"><input id="bf-fb-note-${idx}" type="text" maxlength="500" placeholder="可选：哪部分太浅或偏题？（回车保存）" value="${escapeHtml(draftVal)}" onkeydown="if(event.key==='Enter'){submitBriefingFeedback(${idx}, '${escapeHtml(fb?.signal || 'shallow')}', true)}" /><button type="button" class="btn" onclick="submitBriefingFeedback(${idx}, '${escapeHtml(fb?.signal || 'shallow')}', true)">保存</button></div>` : ''}
      </div></div>${buildResonanceColHtml(slot, syncRunning, st.busyWish)}</article>`;
}

/** @param {any} issue @param {{ todayDate: string, archiveDate: string | null, archiveDates: string[], activeSlotIdx: number, railTab: string }} st */
export function buildNavRailHtml(issue, st) {
  const slots = issue?.slots || [], todayD = st.todayDate || issue?.today || '', activeD = st.archiveDate || issue?.brief_date || todayD;
  const rawDates = st.archiveDates.length ? st.archiveDates.slice(0, 8) : (activeD ? [activeD] : []);
  const datesHtml = rawDates.filter(d => /^\d{4}-\d{2}-\d{2}$/.test(String(d))).map((d, i) =>
    `<button type="button" class="bf-tree-item${d === activeD ? ' active' : ''}" onclick="${d === todayD ? 'briefingBackToday()' : `briefingSelectArchive('${d}')`}"><span>${i === 0 && d === todayD ? `今日 · ${d}` : d}</span><span class="bf-tree-cnt">${d === activeD ? slots.length : ''}</span></button>`
  ).join('');
  const tocHtml = slots.map((/** @type {any} */ s) => {
    const idx = Number(s.slot_index);
    return `<button type="button" class="bf-tree-item${idx === st.activeSlotIdx ? ' active' : ''}" data-slot="${idx}" onclick="selectBriefingSlot(${idx}, true)"><span>§0${idx + 1} ${escapeHtml(s.topic || '')}</span><span class="bf-tree-cnt">${(s.payload?.books || []).length}</span></button>`;
  }).join('');
  return `<div class="bf-nav-group">§01 早报期次</div>${datesHtml}
    <div class="bf-nav-group">§02 本期主线</div>${tocHtml || '<span style="font-size:12px;color:var(--text-dim);padding:4px 10px;">待生成</span>'}
    <div class="bf-nav-group">§03 工作台视图</div>
    <button type="button" class="bf-tree-item${st.railTab === 'dossier' ? ' active' : ''}" onclick="switchBriefingRailTab('dossier')"><span>关联藏书卷宗</span></button>
    <button type="button" class="bf-tree-item" onclick="openBriefingHistory()"><span>历史主题列表</span></button>
    <button type="button" class="bf-tree-item${st.railTab === 'panel' ? ' active' : ''}" onclick="switchBriefingRailTab('panel')"><span>源设置与 AI 记忆</span></button>`;
}

/** @param {HTMLElement | null} centerEl @returns {number | null} */
export function findVisibleBriefingSlot(centerEl) {
  const rows = centerEl?.querySelectorAll?.('.ledger-row[data-slot]');
  if (!rows?.length || !centerEl) return null;
  const cRect = centerEl.getBoundingClientRect();
  if (centerEl.scrollTop + centerEl.clientHeight >= centerEl.scrollHeight - 24) {
    return Number(rows[rows.length - 1].getAttribute('data-slot'));
  }
  const threshold = cRect.top + Math.max(80, cRect.height * 0.38);
  let active = Number(rows[0].getAttribute('data-slot'));
  rows.forEach((row) => {
    if (row.getBoundingClientRect().top <= threshold) active = Number(row.getAttribute('data-slot'));
  });
  return active;
}

/** @param {HTMLElement} root */
export function ensureWorkbenchShell(root) {
  if (root.querySelector('#bf-center-slot')) return;
  root.innerHTML = `<div class="bf-workbench"><aside class="bf-nav" id="bf-nav-slot"></aside><section class="bf-center" id="bf-center-slot"></section><div class="bf-sheet-backdrop" id="bf-backdrop" onclick="toggleBriefingDrawer(false)"></div><aside class="bf-detail is-closed-mobile" id="bf-detail-rail"><div class="bf-rail-tabs" id="bf-rail-tabs"></div><div id="bf-dossier-body"></div><div id="briefing-panel-slot" style="display:none;"></div></aside></div><footer class="bf-status" id="bf-status-bar"></footer>`;
  root.querySelector('#bf-center-slot')?.addEventListener?.('scroll', () => { /** @type {any} */ (window).onBriefingCenterScroll?.(); }, { passive: true });
}

/** @param {any} issue @param {any} st @param {boolean} isRunning @param {boolean} isCapped @param {string} dStr @param {string} wd */
export function buildCenterHtml(issue, st, isRunning, isCapped, dStr, wd) {
  const slots = issue?.slots || [], syncRunning = Boolean(issue?.wishlist_sync?.running);
  const leadSlot = slots.find((/** @type {any} */ s) => s.payload?.slot_status !== 'empty_pool') || slots[0];
  const leadIdx = leadSlot ? Number(leadSlot.slot_index) : 0;
  const bodyHtml = st.offline && !issue
    ? '<div class="bf-banner is-amber"><span>当前处于离线模式，每日思想早报暂不可用（连接服务器后恢复）。</span></div>'
    : (st.loading || isRunning) && !slots.length
      ? `${isRunning ? '<div class="bf-banner is-info"><span>正在后台合成今日早报，预计 30–60 秒，完成后自动更新…</span></div>' : ''}<div class="bf-skeleton"></div><div class="bf-skeleton"></div><div class="bf-skeleton"></div>`
      : st.loadError && !issue
        ? `<div class="bf-banner is-rose"><span>${escapeHtml(st.loadError)}</span><button type="button" class="btn" onclick="loadBriefingView()">重试</button></div>`
        : !slots.length
          ? '<div class="bf-banner is-info"><span>尚未生成每日思想早报，点击下方按钮开始首期合成。</span><button type="button" class="btn btn-primary" onclick="refreshBriefing(false)">生成第一期早报</button></div>'
          : `<div class="bf-ledger">${slots.map((/** @type {any} */ s) => buildLedgerRowHtml(s, issue.feedback, syncRunning, st, Number(s.slot_index) === leadIdx)).join('')}</div>`;
  const offInline = st.offline && issue ? '<div class="bf-banner is-amber"><span>当前处于离线模式，以下为本地缓存内容（重刷与同步已禁用）。</span></div>' : '';
  const errInline = st.loadError && issue ? `<div class="bf-banner is-rose"><span>${escapeHtml(st.loadError)}</span><button type="button" class="btn" onclick="loadBriefingView()">重试</button></div>` : '';
  const refInline = st.isRefreshing && slots.length && issue?.latest_run?.status !== 'running' ? '<div class="bf-banner is-info"><span>正在后台重新合成今日早报，完成后自动更新…</span></div>' : '';
  const bottomActions = `<div class="bf-bottom-actions"><button type="button" class="btn btn-primary" ${isRunning || isCapped || st.offline ? 'disabled' : ''} onclick="refreshBriefing(true)">${isRunning ? '合成中…' : '立即重刷'}</button><button type="button" class="btn" onclick="copyBriefingMarkdown()">复制早报笔记</button><button type="button" class="btn" onclick="openBriefingHistory()">历史主题列表</button><button type="button" class="btn" onclick="toggleBriefingDrawer()">历史与源设置</button></div>`;
  return `<button type="button" class="btn m-only" style="margin-bottom:10px;" onclick="switchTab('tonight')">‹ 返回今晚</button>
    <div class="bf-issue-rule${isRunning ? ' is-running' : ''}"><span>第 ${escapeHtml(dStr)} 期 · ${wd} · ${slots.length} 专题</span><span>深度求索 · 今日早报 ¥${Number(issue?.spent_cny || 0).toFixed(2)} / ¥${Number(issue?.cap_cny || 0).toFixed(2)}</span></div>
    ${offInline}${errInline}${refInline}${buildBannersHtml(issue, st.archiveDate)}${bodyHtml}${bottomActions}`;
}
