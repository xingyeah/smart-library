// The HTML of the book dialog's blocks. Pure text-to-markup: the dialog's own behaviour lives in book_modal.js, and
// every button here calls a global the page exposes (toggleModalWant, saveBookMeta, ...).
import { COVER_DETAIL_WIDTH, RATING_SOURCE_NAMES } from './state.js';
import { escapeHtml, bookCoverImgHtml } from './utils.js';
import { icon, favoriteLabelHtml, wantLabelHtml } from './icons.js';
import { authorLinksHtml, getReaderButtonHtml, sourceQualityText, userRatingHtml } from './shelf_render.js';

/** The corner block of the book dialog; b is a /api/books/{id} answer. */
export function detailCornerHtml(b) {
  const hideMenu = "document.getElementById('detail-more-menu').classList.add('hidden')";
  return `
    <div class="detail-corner">
      <button class="btn" onclick="event.stopPropagation(); document.getElementById('detail-more-menu').classList.toggle('hidden')" aria-label="更多">${icon('more')}</button>
      <button class="btn" onclick="closeBookModal()" aria-label="关闭">${icon('close')}</button>
      <div class="detail-more-menu hidden" id="detail-more-menu">
        <button id="modal-more-want-btn" onclick="toggleModalWant(${b.id}); ${hideMenu}">${b.reading_status === 'want' ? '取消想读' : '想读'}</button>
        <button id="modal-more-fav-btn" onclick="toggleModalFavorite(${b.id}); ${hideMenu}">${b.is_favorite ? '取消喜欢' : '喜欢'}</button>
        ${window.libraryAppOffline ? `<button onclick="toggleAppOfflineCopy(${b.id})">${window.libraryAppOffline.has(b.id) ? '删除离线副本' : '下载离线'}</button>` : ''}
        <button class="danger" onclick="triggerDeleteBook(${b.id})" title="文件移到 data/removed_books/，从书库移除">删除本书</button>
      </div>
    </div>`;
}

// External ratings, falling back to the douban columns of the book itself for books enriched before external_meta
function externalRatings(b) {
  const ratings = ((b.external_meta && b.external_meta.ratings) || [])
    .filter(r => Number(r.rating) > 0 || Number(r.raw_rating) > 0);
  if (ratings.length || !(Number(b.douban_rating) > 0)) return ratings;
  return [{ source: 'douban', raw_rating: Number(b.douban_rating), votes: Number(b.douban_votes || 0) }];
}

// One quiet line under the author: the composite score stands out, the rest reads as plain facts
function detailMetaHtml(b) {
  const composite = b.external_meta && b.external_meta.composite;
  const parts = externalRatings(b).map(r => {
    const votes = r.votes ? `（${Number(r.votes).toLocaleString()} 人）` : '';
    return `${escapeHtml(RATING_SOURCE_NAMES[r.source] || r.source)} ${escapeHtml(r.raw_rating || r.rating)}${votes}`;
  });
  parts.push(escapeHtml(b.category), escapeHtml(String(b.primary_format || '').toUpperCase()), escapeHtml(sourceQualityText(b)));
  const compositeHtml = composite
    ? `<span class="detail-score" title="综合分：按评价人数加权，人少时向 7.5 收敛">${icon('star')}${Number(composite).toFixed(1)}</span>`
    : '';
  return `<div class="detail-meta">${compositeHtml}<span>${parts.filter(Boolean).join(' · ')}</span></div>`;
}

/** The head block of the book dialog; b is a /api/books/{id} answer. */
export function detailHeadHtml(b) {
  const others = [b.translator ? `${b.translator} 译` : '', b.publisher, b.pub_year].filter(Boolean).map(escapeHtml);
  const people = [authorLinksHtml(b), ...others].filter(Boolean);
  return `
    <div class="detail-head">
      ${b.cover_path ? `<img class="detail-cover" src="${escapeHtml(b.cover_path)}?w=${COVER_DETAIL_WIDTH}" alt="" onerror="this.remove()" />` : ''}
      <div class="detail-main">
        <h2 class="detail-title" onclick="this.classList.toggle('expanded')" title="${escapeHtml(b.title)}">${escapeHtml(b.clean_title || b.title)}</h2>
        ${b.subtitle ? `<div class="detail-subtitle">${escapeHtml(b.subtitle)}</div>` : ''}
        <div class="detail-people">${people.join(' · ')}</div>
        ${detailMetaHtml(b)}
        <div class="detail-actions">
          ${getReaderButtonHtml(b)}
          <button id="modal-want-btn" class="btn${b.reading_status === 'want' ? ' fav-active' : ''}" onclick="toggleModalWant(${b.id})">${wantLabelHtml(b.reading_status === 'want')}</button>
          <button id="modal-fav-btn" class="btn${b.is_favorite ? ' fav-active' : ''}" onclick="toggleModalFavorite(${b.id})">${favoriteLabelHtml(b.is_favorite)}</button>
        </div>
        ${userRatingHtml(b)}
      </div>
    </div>`;
}

/** The summary block of the book dialog; b is a /api/books/{id} answer. */
export function detailSummaryHtml(b) {
  const points = (b.core_points || []).map(point => `<li>${escapeHtml(point)}</li>`).join('');
  return `
    <section class="detail-section">
      <div class="detail-section-head">
        <h3>简介</h3>
        <button id="btn-ai-refresh" class="detail-link" onclick="triggerAiRefresh(${b.id})">AI 重新提炼</button>
      </div>
      <p class="detail-summary${b.summary ? '' : ' is-empty'}">${escapeHtml(b.summary || '暂无简介。点右上方“AI 重新提炼”可从正文生成。')}</p>
      ${b.target_audience ? `<p class="detail-note"><b>适合读者</b>　${escapeHtml(b.target_audience)}</p>` : ''}
      ${points ? `<div class="detail-note"><b>看点</b><ul>${points}</ul></div>` : ''}
    </section>`;
}

/** The reviews block of the book dialog; b is a /api/books/{id} answer. */
export function detailReviewsHtml(b) {
  const reviews = ((b.external_meta && b.external_meta.reviews) || []).slice(0, 6);
  if (!reviews.length) return '';
  return `
    <section class="detail-section">
      <div class="detail-section-head"><h3>读者短评</h3></div>
      ${reviews.map(rv => `
        <div class="detail-review">
          <p>${escapeHtml(rv.content)}</p>
          <div class="detail-review-by">${escapeHtml(rv.author || '读者')} · ${escapeHtml(RATING_SOURCE_NAMES[rv.source] || rv.source || '外部')}</div>
        </div>`).join('')}
    </section>`;
}

/** The similar block of the book dialog; b is a /api/books/{id} answer. */
export function detailSimilarHtml(similarBooks) {
  const items = similarBooks.map(sb => `
    <div class="detail-similar" onclick="openBookModal(${sb.id})">
      <div class="book-cover sim-cover">
        <div class="cover-fallback-title">${escapeHtml(sb.clean_title || sb.title)}</div>
        ${bookCoverImgHtml(sb)}
      </div>
      <div style="min-width:0;">
        <div class="detail-similar-title">${escapeHtml(sb.clean_title || sb.title)}</div>
        <div class="detail-similar-by">${escapeHtml(sb.author)} · <span style="color:var(--accent-text);">相似度 ${sb.similarity}%</span></div>
      </div>
    </div>`).join('');
  if (!items) return '';
  return `
    <section class="detail-section">
      <div class="detail-section-head"><h3>相似的书</h3></div>
      <div class="detail-similar-grid">${items}</div>
    </section>`;
}

// Things looked up now and then: the contents, the files on disk and the edit form fold away at the bottom
/** The folds block of the book dialog; b is a /api/books/{id} answer. */
export function detailFoldsHtml(b) {
  const chapters = b.toc_text ? b.toc_text.split(' | ') : [];
  return `
    <section class="detail-section detail-folds">
      ${chapters.length ? `
      <details>
        <summary>目录 · ${chapters.length} 节</summary>
        <div class="detail-toc">${chapters.map(ch => `<div>${escapeHtml(ch)}</div>`).join('')}</div>
      </details>` : ''}
      <details>
        <summary>文件 · ${(b.files || []).length} 个版本</summary>
        ${detailFilesHtml(b)}
        <button class="btn" style="margin-top:8px; font-size:12px; padding:3px 10px;" onclick="triggerSplitFromModal(${b.id})" title="检查这些文件是不是混进了别的书，是就拆开">重新整理拆分</button>
      </details>
      <details>
        <summary>修订书目信息</summary>
        ${detailEditFormHtml(b)}
      </details>
    </section>`;
}

function detailFilesHtml(b) {
  return (b.files || []).map(f => `
    <div class="detail-file">
      <div style="min-width:0; word-break:break-all;">
        <span class="tag-xs fmt">${escapeHtml(f.format)}</span>
        <span class="tag-xs cat">${escapeHtml(f.source_name)}</span>
        <div class="detail-file-path">${escapeHtml(f.original_path)}</div>
        ${f.archived_path ? `<div class="detail-file-path">书库：${escapeHtml(f.archived_path)}</div>` : ''}
      </div>
      <a class="btn" style="padding:4px 10px; font-size:12px; text-decoration:none; flex-shrink:0;" href="/api/books/${b.id}/download?file_id=${f.id}">${icon('download')}下载</a>
    </div>`).join('');
}

function detailEditFormHtml(b) {
  const fields = [['edit-title', '书名', b.title, ''], ['edit-author', '作者', b.author, ''],
    ['edit-category', '分类', b.category, ''], ['edit-pub-year', '出版年份', b.pub_year, '如 2024'],
    ['edit-publisher', '出版社', b.publisher, '出版社名称']];
  return `
    <div class="detail-edit-grid">
      ${fields.map(([id, label, value, hint]) => `
        <label>${label}<input id="${id}" class="search-input" placeholder="${hint}" value="${escapeHtml(value || '')}" /></label>`).join('')}
    </div>
    <label class="detail-edit-summary">简介<textarea id="edit-summary" class="textarea-lg" rows="3">${escapeHtml(b.summary)}</textarea></label>
    <button class="btn btn-primary" style="margin-top:10px;" onclick="saveBookMeta(${b.id})">保存并重算向量</button>`;
}
