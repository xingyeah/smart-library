import { appState, shelfFilters, COVER_DETAIL_WIDTH, MOBILE_QUERY, RATING_SOURCE_NAMES } from './state.js';
import { escapeHtml, bookCoverImgHtml } from './utils.js';
import { icon, favoriteLabelHtml, wantLabelHtml } from './icons.js';
import { authorLinksHtml, getReaderButtonHtml, sourceQualityText, syncBookCards, userRatingHtml } from './shelf_render.js';
import { loadStats } from './api.js';
import { loadShelfBooks } from './shelf.js';
import { loadMismergedBooks } from './organize.js';
import { homeDetailHtml, homeSimilarHtml } from './home_detail.js';
import { dropTonightBook } from './tonight.js';
import { loadBriefingView } from './briefing.js';
import {
  detailCornerHtml, detailFoldsHtml, detailHeadHtml, detailReviewsHtml, detailSimilarHtml, detailSummaryHtml,
} from './book_detail_html.js';

// The phone shows the modal full screen, so the loading and error states need their own way back
function bookModalStatusHtml(message) {
  return `<div style="padding:40px 20px;text-align:center;color:var(--text-muted);">
    <div>${escapeHtml(message)}</div>
    <button class="btn" style="margin-top:18px;" onclick="closeBookModal()">‹ 返回</button>
  </div>`;
}

// The card the reader clicked already has the title and author; show them instead of a blank box
function loadingModalHtml(bookId) {
  const card = document.querySelector(`.book-card[data-book-id="${Number(bookId)}"], .home-row[data-book-id="${Number(bookId)}"]`);
  const title = card ? card.querySelector('.book-title')?.getAttribute('title') : '';
  if (!title) return bookModalStatusHtml('正在加载书籍详情...');
  const author = card.querySelector('.book-author')?.textContent || '';
  return `<div style="padding:28px 28px 8px;">
      <div class="detail-title" style="cursor:default;">${escapeHtml(title)}</div>
      <div style="margin-top:6px;color:var(--text-muted);">${escapeHtml(author)}</div>
    </div>
    ${bookModalStatusHtml('正在加载书籍详情...')}`;
}

async function fetchBookDetail(bookId) {
  try {
    const r = await fetch(`/api/books/${bookId}`);
    const b = await r.json();
    return r.ok ? { book: b } : { error: b.error || `服务器返回 ${r.status}` };
  } catch (e) {
    console.error('book detail failed', bookId, e);
    return { error: '连不上服务器' };
  }
}

// The desktop home shows a short detail in its right column; everywhere else, and for 完整详情, the dialog
const isHomeDetail = () => appState.currentTab === 'shelf' && !window.matchMedia(MOBILE_QUERY).matches;

const DIALOG_TARGET = {
  boxId: 'book-modal-content', shellId: 'book-modal',
  html: b => `${detailCornerHtml(b)}${detailHeadHtml(b)}${detailSummaryHtml(b)}${detailReviewsHtml(b)}
    <div id="detail-similar-slot"></div>${detailFoldsHtml(b)}`,
  similarHtml: items => detailSimilarHtml(items),
};
const PANEL_TARGET = { boxId: 'home-detail-body', shellId: 'home-detail', html: homeDetailHtml, similarHtml: homeSimilarHtml };

let detailRequestSeq = 0;

function detailBox() {
  return document.getElementById(isHomeDetail() && !isDialogOpen() ? PANEL_TARGET.boxId : DIALOG_TARGET.boxId);
}

const isDialogOpen = () => document.getElementById('book-modal').classList.contains('open');

/** A book's detail: in the desktop home's right column, otherwise as a dialog. */
export function openBookModal(bookId) {
  return showBookDetail(bookId, isHomeDetail() && !isDialogOpen() ? PANEL_TARGET : DIALOG_TARGET);
}

/** A book's whole detail as a dialog, also on the desktop home. */
export function openBookDialog(bookId) {
  return showBookDetail(bookId, DIALOG_TARGET);
}

function renderBookDetail(b, target) {
  // One detail on the page at a time: both places use the same element ids
  const otherTarget = target === PANEL_TARGET ? DIALOG_TARGET : PANEL_TARGET;
  document.getElementById(otherTarget.boxId).innerHTML = '';
  document.getElementById(target.boxId).innerHTML = target.html(b);
  loadSimilarBooks(b.id, target);
}

async function showBookDetail(bookId, target) {
  const box = document.getElementById(target.boxId);
  document.getElementById(target.shellId).classList.add('open');
  box.innerHTML = loadingModalHtml(bookId);

  // Walking the home list with j/k opens one detail after another; only the last one asked for may land
  const seq = ++detailRequestSeq;
  const { book: b, error } = await fetchBookDetail(bookId);
  if (seq !== detailRequestSeq) return;
  if (error) {
    box.innerHTML = bookModalStatusHtml(`详情加载失败：${error}`);
    return;
  }
  appState.currentActiveBookDetail = b;
  renderBookDetail(b, target);
}

// The vector search and its rows are most of the detail's cost, so they arrive after the detail shows
async function loadSimilarBooks(bookId, target) {
  let items = [];
  try {
    const r = await fetch(`/api/books/${bookId}/similar`);
    if (r.ok) items = (await r.json()).items || [];
  } catch (e) {
    console.error('similar books failed', bookId, e);
  }
  const slot = document.getElementById('detail-similar-slot');
  // Another book may have been opened while this was loading
  if (!slot || !appState.currentActiveBookDetail || appState.currentActiveBookDetail.id !== bookId) return;
  slot.outerHTML = target.similarHtml(items);
}

export function closeBookModal() {
  const wasDialog = isDialogOpen();
  document.getElementById('book-modal').classList.remove('open');
  // The dialog over the desktop home emptied the right column; leaving it puts the short detail back
  if (wasDialog && isHomeDetail() && appState.currentActiveBookDetail) {
    renderBookDetail(appState.currentActiveBookDetail, PANEL_TARGET);
    return;
  }
  document.getElementById('home-detail').classList.remove('open');
}

function _syncModalStatusButtons(book) {
  const wantBtn = document.getElementById('modal-want-btn');
  const moreWantBtn = document.getElementById('modal-more-want-btn');
  const isWant = book.reading_status === 'want';
  if (wantBtn) {
    wantBtn.classList.toggle('fav-active', isWant);
    wantBtn.innerHTML = wantLabelHtml(isWant);
  }
  if (moreWantBtn) moreWantBtn.textContent = isWant ? '取消想读' : '想读';

  const favBtn = document.getElementById('modal-fav-btn');
  const moreFavBtn = document.getElementById('modal-more-fav-btn');
  const isFav = Boolean(book.is_favorite);
  if (favBtn) {
    favBtn.classList.toggle('fav-active', isFav);
    favBtn.innerHTML = favoriteLabelHtml(isFav);
  }
  if (moreFavBtn) moreFavBtn.textContent = isFav ? '取消喜欢' : '喜欢';
}

export async function toggleModalWant(bookId) {
  const curr = appState.currentActiveBookDetail;
  const nextSt = (curr && curr.id === bookId && curr.reading_status === 'want') ? 'unread' : 'want';
  const r = await fetch(`/api/books/${bookId}/meta`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ reading_status: nextSt }),
  });
  if (!r.ok) return;
  const updated = await r.json();
  if (appState.currentActiveBookDetail && appState.currentActiveBookDetail.id === bookId) {
    appState.currentActiveBookDetail.reading_status = updated.reading_status || nextSt;
    _syncModalStatusButtons(appState.currentActiveBookDetail);
  }
  syncBookCards(bookId, { readingStatus: updated.reading_status || nextSt });
  loadStats();
  if (appState.currentTab === 'shelf') loadShelfBooks(shelfFilters.page);
}

export async function toggleModalFavorite(bookId) {
  const curr = appState.currentActiveBookDetail;
  const nextVal = !(curr && curr.id === bookId && curr.is_favorite);
  const r = await fetch(`/api/books/${bookId}/meta`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ is_favorite: nextVal }),
  });
  if (!r.ok) return;
  const updated = await r.json();
  if (appState.currentActiveBookDetail && appState.currentActiveBookDetail.id === bookId) {
    appState.currentActiveBookDetail.is_favorite = updated.is_favorite ? 1 : 0;
    _syncModalStatusButtons(appState.currentActiveBookDetail);
  }
  syncBookCards(bookId, { isFavorite: Boolean(updated.is_favorite ?? nextVal) });
  loadStats();
  if (appState.currentTab === 'shelf') loadShelfBooks(shelfFilters.page);
}

export async function setModalUserRating(bookId, star) {
  const curr = appState.currentActiveBookDetail;
  const currentVal = curr && curr.id === bookId ? Number(curr.user_rating || 0) : 0;
  const nextRating = currentVal === star ? 0 : star;
  const r = await fetch(`/api/books/${bookId}/meta`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ user_rating: nextRating }),
  });
  if (!r.ok) return;
  const updated = await r.json();
  const saved = Number(updated.user_rating ?? nextRating);
  if (appState.currentActiveBookDetail && appState.currentActiveBookDetail.id === bookId) {
    appState.currentActiveBookDetail.user_rating = saved;
  }
  document.querySelectorAll(`.detail-user-rating[data-book-id="${Number(bookId)}"]`).forEach(el => {
    el.querySelectorAll('.star-rate-btn').forEach(btn => {
      btn.classList.toggle('active', saved >= Number(btn.getAttribute('data-star') || 0));
    });
    const label = el.querySelector('.detail-user-rating-val');
    if (label) label.textContent = saved > 0 ? `${saved} 星` : '未评分';
  });
  loadStats();
  syncTabAfterBookEdit();
}

function syncTabAfterBookEdit() {
  if (appState.currentTab === 'shelf') loadShelfBooks(shelfFilters.page);
  else if (appState.currentTab === 'briefing') loadBriefingView();
}

export async function saveBookMeta(bookId) {
  const title = /** @type {HTMLInputElement} */ (document.getElementById('edit-title')).value.trim();
  const author = /** @type {HTMLInputElement} */ (document.getElementById('edit-author')).value.trim();
  const category = /** @type {HTMLInputElement} */ (document.getElementById('edit-category')).value.trim();
  const pub_year = (/** @type {HTMLInputElement | null} */ (document.getElementById('edit-pub-year'))?.value || '').trim();
  const publisher = (/** @type {HTMLInputElement | null} */ (document.getElementById('edit-publisher'))?.value || '').trim();
  const summary = /** @type {HTMLTextAreaElement} */ (document.getElementById('edit-summary')).value.trim();
  await fetch(`/api/books/${bookId}/meta`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ title, author, category, pub_year, publisher, summary }),
  });
  openBookModal(bookId);
  syncTabAfterBookEdit();
}

// AI never renames a book on its own: the user edits or rejects its suggestion here
function showTitleProposal(bookId, currentTitle, proposedTitle) {
  // The dialog and the home's short detail each have a head block; the proposal goes under it
  const head = detailBox().querySelector('.detail-head, .home-detail-head');
  if (!head) return;
  head.insertAdjacentHTML('afterend', `
    <div class="detail-title-proposal" id="detail-title-proposal">
      <label for="proposed-title-input">AI 建议的书名（可修改）</label>
      <input id="proposed-title-input" type="text" value="${escapeHtml(proposedTitle)}" />
      <div class="detail-title-proposal-current">当前：${escapeHtml(currentTitle)}</div>
      <div class="detail-title-proposal-actions">
        <button class="btn btn-primary" onclick="acceptProposedTitle(${bookId})">使用此书名</button>
        <button class="btn" onclick="document.getElementById('detail-title-proposal').remove()">保留原名</button>
      </div>
    </div>`);
}

export async function acceptProposedTitle(bookId) {
  const title = /** @type {HTMLInputElement} */ (document.getElementById('proposed-title-input')).value.trim();
  if (!title) return;
  const resp = await fetch(`/api/books/${bookId}/meta`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ title }),
  });
  if (!resp.ok) { alert('书名保存失败'); return; }
  openBookModal(bookId);
  syncTabAfterBookEdit();
}

export async function triggerAiRefresh(bookId) {
  const btn = /** @type {HTMLButtonElement | null} */ (document.getElementById('btn-ai-refresh'));
  if (!btn || btn.disabled) return;
  const originalHtml = btn.innerHTML;
  btn.disabled = true;
  btn.textContent = '正在分析正文并重构...';

  try {
    const resp = await fetch(`/api/books/${bookId}/enrich_refresh`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({}),
    });
    const data = await resp.json();
    if (!resp.ok || !data.ok) {
      throw new Error(data.error || 'AI 优化请求失败');
    }
    await openBookModal(bookId);
    if (data.enriched && data.enriched.proposed_title) showTitleProposal(bookId, data.book.title, data.enriched.proposed_title);
    syncTabAfterBookEdit();
  } catch (err) {
    alert('AI 纠错优化失败：' + (err.message || '请检查网络或 API Key'));
    btn.disabled = false;
    btn.innerHTML = originalHtml;
  }
}

// The title is read here, not passed through onclick: a book title with a backslash could break out of the attribute
export async function postBookDelete(bookId, confirmedFileIds) {
  const resp = await fetch(`/api/books/${bookId}/delete`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(confirmedFileIds ? { confirmed_file_ids: confirmedFileIds } : {}),
  });
  return { status: resp.status, data: await resp.json() };
}

export function multiFileDeleteMessage(displayTitle, files) {
  const others = files.filter(f => f.looks_like_other_book);
  const lines = files.map((f, i) => `  ${i + 1}. ${f.name}${f.looks_like_other_book ? '  ← 疑似别的书' : ''}`).join('\n');
  const warning = others.length
    ? `其中 ${others.length} 个（标「疑似别的书」）看起来是别的书，可能是误合并。建议点【取消】，先用详情里的【重新整理拆分】拆出来再删除。\n\n`
    : '';
  return `《${displayTitle}》关联了 ${files.length} 个文件，删除会把它们全部移到 data/removed_books/：\n\n${lines}\n\n${warning}确定全部删除吗？`;
}

export async function triggerDeleteBook(bookId) {
  const book = (appState.currentActiveBookDetail && appState.currentActiveBookDetail.id === bookId) ? appState.currentActiveBookDetail : {};
  const displayTitle = book.title || '本书';
  // A multi-file book is confirmed against the server's own file list below; a single file is confirmed here
  if ((book.files || []).length <= 1
      && !confirm(`确定要删除《${displayTitle}》吗？\n\n文件会移到 data/removed_books/，可以找回；书架和搜索里不再出现。`)) return;
  try {
    let res = await postBookDelete(bookId, null);
    if (res.status === 409 && res.data.needs_confirmation) {
      if (!confirm(multiFileDeleteMessage(displayTitle, res.data.files))) return;
      res = await postBookDelete(bookId, res.data.files.map(f => f.id));
    }
    if (res.status !== 200 || !res.data.ok) throw new Error(res.data.error || '删除操作未成功');
    closeBookModal();
    alert(`已删除《${displayTitle}》，文件已移至 data/removed_books/`);
    if (typeof appState.currentTab !== 'undefined' && appState.currentTab === 'shelf' && typeof loadShelfBooks === 'function') {
      loadShelfBooks(shelfFilters.page);
    }
    if (appState.currentTab === 'tonight') dropTonightBook(bookId);
    if (typeof loadStats === 'function') loadStats();
  } catch (err) {
    alert('删除图书失败：' + (err.message || '请检查系统状态'));
  }
}

export async function triggerSplitFromModal(bookId) {
  if (!confirm('确定要对本书关联的文件进行拓扑重新整理与拆分吗？\n\n系统将自动把互不兼容的其它异构书籍独立拆出立户，原书保留其主版本。')) return;
  try {
    const resp = await fetch('/api/organize/split_mismerged', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ book_id: bookId }),
    });
    const d = await resp.json();
    if (!resp.ok || !d.ok) {
      throw new Error(d.error || '拆分处理失败');
    }
    const createdCount = (d.created_books || []).length;
    if (createdCount === 0) {
      alert('经算法检测，本书关联文件完全同属一书，无需拆分。');
    } else {
      alert(`已成功拆分出 ${createdCount} 本独立图书！\n` + d.created_books.map(b => `• 《${b.title}》 (${b.file_count} 个文件)`).join('\n'));
      await openBookModal(bookId);
      if (typeof appState.currentTab !== 'undefined' && appState.currentTab === 'shelf' && typeof loadShelfBooks === 'function') {
        loadShelfBooks(shelfFilters.page);
      }
      if (typeof loadStats === 'function') {
        loadStats();
      }
    }
  } catch (err) {
    alert('拆分异常合并失败：' + (err.message || '请检查系统状态'));
  }
}

