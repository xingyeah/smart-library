// The first words on the screen, saved with the reading progress. Another app lays out the chapter differently, so its
// scroll position says little here; the words are the same. The server looks for them too: backend/reading_position.py.
import { placeBelow, placeTop, readerScroller, readingWindow } from './eink_page.js';
import { isEinkMode } from './state.js';

const WORDS_CHARS = 120;
const MAX_SAVED_CHARS = 200;  // what the server keeps
const PIECE_CHARS = 40;
// Pieces are tried one by one: a note or an image may split the words in one app and not in the other
const PIECE_STARTS = [0, 20, 40];
const MIN_PIECE_CHARS = 8;
const INVISIBLE = /[\s\u00ad\u200b\ufeff]+/g;
const TRANSLATION = '.bilingual-trans-block';
const BLOCKS = 'p, div, li, h1, h2, h3, h4, h5, h6, blockquote, td, th, dt, dd, pre, section, figcaption';

/** @typedef {import('./eink_page.js').Place} Place */

/** @param {string} text */
export function squeeze(text) {
  return text.replace(INVISIBLE, '');
}

/**
 * Where `words` are in `text` (both squeezed), the occurrence closest to the share `near` of the text; -1 if nowhere.
 * @param {string} text
 * @param {string} words
 * @param {number} near
 */
export function findWords(text, words, near) {
  for (const start of PIECE_STARTS) {
    const piece = words.slice(start, start + PIECE_CHARS);
    if (piece.length < MIN_PIECE_CHARS) break;
    let closest = -1;
    for (let at = text.indexOf(piece); at >= 0; at = text.indexOf(piece, at + 1)) {
      if (closest < 0 || Math.abs(at - near * text.length) < Math.abs(closest - near * text.length)) closest = at;
    }
    if (closest >= 0) return Math.max(0, closest - start);
  }
  return -1;
}

/** The chapter's own text nodes in reading order, without the translations shown between them. @returns {Text[]} */
function originalTextNodes() {
  const walker = document.createTreeWalker(document.getElementById('reader-article-body'), NodeFilter.SHOW_TEXT);
  const nodes = [];
  while (walker.nextNode()) {
    const node = /** @type {Text} */ (walker.currentNode);
    if (!node.parentElement.closest(TRANSLATION)) nodes.push(node);
  }
  return nodes;
}

function windowTop() {
  return isEinkMode() ? readingWindow().top : readerScroller().getBoundingClientRect().top;
}

/** The place in the original that a place in its translation stands for, about as far along. @returns {Place} */
function inOriginal(place, top) {
  const element = place.node instanceof Element ? place.node : place.node.parentElement;
  const translation = element.closest(TRANSLATION);
  if (!translation || !translation.previousElementSibling) return place;
  const rect = translation.getBoundingClientRect();
  const original = translation.previousElementSibling;
  let left = Math.floor(original.textContent.length * Math.min(1, Math.max(0, (top - rect.top) / rect.height)));
  const walker = document.createTreeWalker(original, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const node = /** @type {Text} */ (walker.currentNode);
    if (left < node.length) return { node, offset: left };
    left -= node.length;
  }
  return { node: original, offset: 0 };
}

/** The original text from the top of the screen on, one line for each paragraph; "" when there is none. */
export function wordsBeingRead() {
  const top = windowTop();
  const below = placeBelow(top);
  if (!below) return '';
  const place = inOriginal(below, top);
  let words = '';
  let block = null;
  for (const node of originalTextNodes()) {
    const isStart = node === place.node;
    if (!isStart && !(place.node.compareDocumentPosition(node) & Node.DOCUMENT_POSITION_FOLLOWING)) continue;
    const nodeBlock = node.parentElement.closest(BLOCKS);
    if (nodeBlock !== block) words += '\n';
    block = nodeBlock;
    words += (isStart ? node.data.slice(place.offset) : node.data).replace(/\u00ad/g, '').replace(/\s+/g, ' ');
    if (squeeze(words).length >= WORDS_CHARS) break;
  }
  return words.replace(/ *\n[ \n]*/g, '\n').trim().slice(0, MAX_SAVED_CHARS);
}

/** @returns {Place | null} */
function placeOfWords(words, near) {
  const nodes = originalTextNodes();
  let left = findWords(nodes.map(node => squeeze(node.data)).join(''), squeeze(words), near);
  if (left < 0) return null;
  for (const node of nodes) {
    const length = squeeze(node.data).length;
    if (left >= length) {
      left -= length;
      continue;
    }
    let offset = 0;
    while (left > 0 || !squeeze(node.data[offset])) {
      if (squeeze(node.data[offset])) left -= 1;
      offset += 1;
    }
    return { node, offset };
  }
  return null;
}

/** Brings the words to the top of the screen. Returns false when the chapter does not have them. */
export function scrollToWords(words, near) {
  const place = words ? placeOfWords(words, near) : null;
  if (!place) return false;
  readerScroller().scrollTop += placeTop(place) - windowTop();
  return true;
}
