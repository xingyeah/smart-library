// The contents in Chinese, while the bilingual view is on. Each row holds both titles; reader_bilingual.css shows the
// ones that belong to the view (both, or in 仅看译文 the translation alone where there is one).
import { readerState } from './state.js';
import { escapeHtml } from './utils.js';
import { getTransEngine } from './reader_translate.js';

const HAS_ENGLISH_WORD = /[a-zA-Z]{3,}/;
const HAS_CHINESE = /[\u4e00-\u9fff]/;
// One model call on the server. The batches are always cut the same way, so the app finds them again offline
const TITLES_PER_BATCH = 12;

/** Translations of the open book's titles, by title. @type {Map<string, string>} */
let translations = new Map();
let translatedBookId = null;
let runningBookId = null;

export function tocTranslation(title) {
  return translatedBookId === readerState.bookId ? translations.get(title) || '' : '';
}

/** Both titles of a row; `fallback` stands in for a chapter without a name. */
export function tocTitleHtml(title, fallback) {
  const translation = tocTranslation(title);
  const original = `<span class="toc-orig">${escapeHtml(title || fallback)}</span>`;
  return translation ? `${original}<span class="toc-zh">${escapeHtml(translation)}</span>` : original;
}

/** Rows grow by a line when translations arrive; the first row on the screen stays where it is. */
function updateRows() {
  const list = document.getElementById('reader-toc-list');
  const rows = /** @type {HTMLElement[]} */ (Array.from(list.querySelectorAll('.reader-toc-item')));
  const listTop = list.getBoundingClientRect().top;
  const firstShown = rows.find(row => row.getBoundingClientRect().bottom > listTop);
  const before = firstShown ? firstShown.getBoundingClientRect().top : 0;
  rows.forEach(row => {
    const entry = readerState.toc[Number(row.id.slice('reader-toc-node-'.length))];
    const label = row.querySelector('.toc-title');
    if (entry && tocTranslation(entry.title) && !label.querySelector('.toc-zh')) label.innerHTML = tocTitleHtml(entry.title, '');
  });
  if (firstShown) list.scrollTop += firstShown.getBoundingClientRect().top - before;
}

async function fetchTranslations(titles) {
  const response = await fetch('/api/translate/batch', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ paragraphs: titles, book_id: readerState.bookId, engine: getTransEngine() }),
  });
  const answer = await response.json();
  if (!answer.ok || !answer.results) throw new Error(answer.error || `HTTP ${response.status}`);
  return answer.results.map(result => result.translation || '');
}

/** Translates the titles that have no translation yet. A failure leaves them in English until the next chapter opens. */
export async function translateToc() {
  const bookId = readerState.bookId;
  if (runningBookId === bookId) return;
  if (translatedBookId !== bookId) {
    translations = new Map();
    translatedBookId = bookId;
  }
  const names = (readerState.toc || []).map(entry => entry.title || '');
  const titles = Array.from(new Set(names)).filter(title => HAS_ENGLISH_WORD.test(title) && !HAS_CHINESE.test(title));
  runningBookId = bookId;
  try {
    for (let start = 0; start < titles.length; start += TITLES_PER_BATCH) {
      const batch = titles.slice(start, start + TITLES_PER_BATCH);
      if (batch.every(title => translations.has(title))) continue;
      const answers = await fetchTranslations(batch);
      if (readerState.bookId !== bookId || !readerState.isOpen) return;
      batch.forEach((title, i) => { if (answers[i]) translations.set(title, answers[i]); });
      updateRows();
      if (!readerState.isBilingual) return;
    }
  } catch (e) {
    console.warn(`Contents of book ${bookId} could not be translated:`, e);
  } finally {
    if (runningBookId === bookId) runningBookId = null;
  }
}
