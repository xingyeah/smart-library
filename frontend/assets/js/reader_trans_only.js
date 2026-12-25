// 仅看译文: with the bilingual view on, a paragraph (EPUB) or page (PDF) gives way to its translation. The original
// goes only once its translation is there (class has-trans), so nothing is ever blank: see reader_bilingual.css.
import { readerScroller, readingWindow } from './eink_page.js';
import { showWholeLines } from './reader_eink.js';
import { alignAllPdfTransBlocks, scrollToPdfPage } from './reader_pdf_view.js';
import { isEinkMode, pdfState, readerState } from './state.js';

const PARAGRAPHS = 'h1, h2, h3, h4, h5, h6, p, div, li, blockquote';
const TRANSLATION = '.bilingual-trans-block';

/** Brings the page and both buttons in line with the setting; it shows only while the bilingual view is on. */
export function applyTransOnly() {
  const isOn = Boolean(readerState.isBilingual && readerState.transOnly);
  const overlay = document.getElementById('immersive-reader-overlay');
  overlay.classList.toggle('pdf-trans-only', isOn && readerState.mode === 'pdf');
  overlay.classList.toggle('html-trans-only', isOn && readerState.mode !== 'pdf');
  const desktopButton = document.getElementById('reader-transonly-btn');
  desktopButton.style.display = readerState.isBilingual ? '' : 'none';
  desktopButton.classList.toggle('active', readerState.transOnly);
  desktopButton.textContent = readerState.transOnly ? '📄 显示原文' : '📃 仅看译文';
  const phoneItem = document.getElementById('m-transonly-item');
  phoneItem.style.display = readerState.isBilingual ? '' : 'none';
  phoneItem.textContent = readerState.transOnly ? '显示原文' : '仅看译文';
}

function isShown(element) {
  return Boolean(element && element.isConnected && element.getBoundingClientRect().height);
}

function firstParagraphBelow(top) {
  return Array.from(document.getElementById('reader-article-body').querySelectorAll(PARAGRAPHS))
    .find(el => !el.querySelector('p, div') && isShown(el) && el.getBoundingClientRect().bottom > top + 1);
}

/**
 * Runs `change` and leaves the paragraph being read at the top of the screen. When the change swaps it with its
 * translation, that one takes its place, as far along as the reader was.
 * @param {() => void} change
 */
export function keepParagraphInPlace(change) {
  const scroller = readerScroller();
  const top = isEinkMode() ? readingWindow().top : scroller.getBoundingClientRect().top;
  const paragraph = firstParagraphBelow(top);
  if (!paragraph) {
    change();
    return;
  }
  const before = paragraph.getBoundingClientRect();
  const readShare = Math.max(0, top - before.top) / before.height;
  const gapAbove = Math.max(0, before.top - top);
  const isTranslation = paragraph.matches(TRANSLATION);
  const original = isTranslation ? paragraph.previousElementSibling : paragraph;
  const translation = isTranslation ? paragraph : paragraph.nextElementSibling;
  change();
  const after = (isShown(original) ? original : translation).getBoundingClientRect();
  jump(() => { scroller.scrollTop += after.top + readShare * after.height - gapAbove - top; });
  if (isEinkMode()) showWholeLines();
}

/** The desktop reader scrolls smoothly; while it glides, pages change height and it ends up on another one. */
function jump(scroll) {
  const scroller = readerScroller();
  scroller.style.scrollBehavior = 'auto';
  scroll();
  scroller.style.scrollBehavior = '';
}

/**
 * Puts a page's translation in with `change`. In 仅看译文 the page image goes at that moment, so pages above the
 * one being read change height; that page stays where it is. (The e-ink reader keeps its own place.)
 * @param {() => void} change
 */
export function keepPdfPageInPlace(change) {
  const page = document.getElementById(`pdf-page-container-${pdfState.currentPage}`);
  if (!page || !readerState.transOnly || isEinkMode()) {
    change();
    return;
  }
  const before = page.getBoundingClientRect().top;
  change();
  jump(() => { readerScroller().scrollTop += page.getBoundingClientRect().top - before; });
}

export function toggleTransOnly() {
  readerState.transOnly = !readerState.transOnly;
  try {
    localStorage.setItem('lib_reader_trans_only', readerState.transOnly ? '1' : '0');
  } catch (e) {
    console.warn('Could not remember the translation-only setting:', e);
  }
  if (readerState.mode !== 'pdf') {
    keepParagraphInPlace(applyTransOnly);
    return;
  }
  const page = pdfState.currentPage || 1;
  applyTransOnly();
  alignAllPdfTransBlocks();
  jump(() => scrollToPdfPage(page, false));  // layout height changes; stay on the same page
}

/** Tables and code keep their original: their translation is one run of words without the columns or line breaks. */
function canGiveWay(paragraph) {
  return !paragraph.querySelector('table, pre') && !paragraph.closest('table, pre');
}

/**
 * Lets paragraphs whose translation arrived give way to it.
 * @param {HTMLElement[]} paragraphs
 */
export function markTranslated(paragraphs) {
  const mark = () => paragraphs.filter(canGiveWay).forEach(paragraph => {
    paragraph.classList.add('has-trans');
    paragraph.classList.toggle('keeps-img', Boolean(paragraph.querySelector('img, svg')));
  });
  if (readerState.isBilingual && readerState.transOnly) keepParagraphInPlace(mark);
  else mark();
}
