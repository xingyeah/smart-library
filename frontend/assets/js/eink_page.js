// E-ink reading, geometry: which slice of the book the screen shows and where it can end without cutting a line.
// The reading window is the space between the two status lines of the phone reader. All heights are viewport px.
import { isEinkMode } from './state.js';

const UNBREAKABLE = 'img, svg, video, canvas, tr, .pdf-page-slot';
// A page that gave way to its translation stays in the layout, invisible, over that translation
const INVISIBLE = '.pdf-trans-only .has-trans > .pdf-page-slot';
const EDGE_SLACK_PX = 1;
const LINE_FOOT_PX = 2;  // room for the tails of the last line
// The boxes of tight lines overlap a little. More than this would cut into Chinese letters, which fill their box
const TEXT_INSET = 0.03;
// Moving past boxes one by one settles after a few steps; a longer chain means the boxes overlap without a gap
const MAX_GAP_STEPS = 40;
const MIN_ADVANCE_PX = 8;
// A block taller than the window is read in slices that repeat this much
const SLICE_OVERLAP_PX = 48;

/** @typedef {{ top: number, bottom: number }} Box */
/** @typedef {{ node: Node, offset: number }} Place */

export function readerScroller() {
  return document.getElementById('reader-main-scroll');
}

function chapterBody() {
  return document.getElementById('reader-article-body');
}

/** @returns {Box} */
export function readingWindow() {
  return {
    top: document.getElementById('m-status-top').getBoundingClientRect().bottom,
    bottom: document.getElementById('m-status-bottom').getBoundingClientRect().top,
  };
}

/** @returns {Box} */
function letterBox(rect) {
  return { top: rect.top + rect.height * TEXT_INSET, bottom: rect.bottom - rect.height * TEXT_INSET };
}

/** One box per line of a text node, none for blank text. @returns {Box[]} */
function lineBoxes(textNode) {
  if (!textNode.data.trim()) return [];
  const range = document.createRange();
  range.selectNodeContents(textNode);
  return Array.from(range.getClientRects()).filter(rect => rect.height > 0).map(letterBox);
}

function isCutAt(box, y) {
  return box.top < y - EDGE_SLACK_PX && box.bottom > y + EDGE_SLACK_PX;
}

/** False for an inline element around blocks (EPUBs wrap whole sections in a <span>): its box leaves the blocks out. */
function hasOwnBox(element) {
  return !element.firstElementChild || getComputedStyle(element).display !== 'inline';
}

/** The lines and images that the height `y` runs through. @returns {Box[]} */
function boxesCutAt(node, y) {
  if (node.nodeType === Node.TEXT_NODE) return lineBoxes(node).filter(box => isCutAt(box, y));
  if (!(node instanceof Element) || node.matches(INVISIBLE)) return [];
  const box = node.getBoundingClientRect();
  if (!isCutAt(box, y) && hasOwnBox(node)) return [];
  if (node.matches(UNBREAKABLE)) return [box];
  return Array.from(node.childNodes).flatMap(child => boxesCutAt(child, y));
}

function gapFrom(y, nextHeight) {
  let gap = y;
  for (let i = 0; i < MAX_GAP_STEPS; i++) {
    const cut = boxesCutAt(chapterBody(), gap);
    if (!cut.length) return gap;
    gap = nextHeight(cut);
  }
  return gap;
}

function gapAbove(y) {
  return gapFrom(y, cut => Math.min(...cut.map(box => box.top)));
}

function gapBelow(y) {
  return gapFrom(y, cut => Math.max(...cut.map(box => box.bottom)));
}

/** Bottom of the last line or image, so blank space after it never becomes an empty screen. */
function lastBoxBottom(node) {
  if (node.nodeType === Node.TEXT_NODE) {
    const boxes = lineBoxes(node);
    return boxes.length ? boxes[boxes.length - 1].bottom : null;
  }
  if (!(node instanceof Element) || node.matches(INVISIBLE)) return null;
  const rect = node.getBoundingClientRect();
  if (!rect.height && hasOwnBox(node)) return null;
  if (node.matches(UNBREAKABLE)) return rect.bottom;
  for (let i = node.childNodes.length - 1; i >= 0; i--) {
    const bottom = lastBoxBottom(node.childNodes[i]);
    if (bottom !== null) return bottom;
  }
  return null;
}

function contentBottom() {
  const bottom = lastBoxBottom(chapterBody());
  return bottom === null ? chapterBody().getBoundingClientRect().top : bottom;
}

/** Top of the highest line or image that reaches below `y`; `best` is the highest one found so far. */
function firstBoxTop(node, y, best = Infinity) {
  if (node.nodeType === Node.TEXT_NODE) {
    return Math.min(best, ...lineBoxes(node).filter(box => box.bottom > y + EDGE_SLACK_PX).map(box => box.top));
  }
  if (!(node instanceof Element) || node.matches(INVISIBLE)) return best;
  const rect = node.getBoundingClientRect();
  if ((rect.bottom <= y + EDGE_SLACK_PX || rect.top >= best) && hasOwnBox(node)) return best;
  if (node.matches(UNBREAKABLE)) return Math.min(best, rect.top);
  return Array.from(node.childNodes).reduce((top, child) => firstBoxTop(child, y, top), best);
}

/** Skips the blank space after a gap, so a screen starts with a line and not with the end of a margin or border. */
function skipBlank(gap) {
  const top = firstBoxTop(chapterBody(), gap);
  return Number.isFinite(top) ? Math.max(gap, top) : gap;
}

/** Where the next screen starts, or null when this one shows the end. @returns {number | null} */
export function nextScreenTop() {
  const { top, bottom } = readingWindow();
  if (contentBottom() <= bottom + EDGE_SLACK_PX) return null;
  const gap = gapAbove(bottom);
  return gap > top + MIN_ADVANCE_PX ? skipBlank(gap) : bottom - SLICE_OVERLAP_PX;
}

/** Where a screen has to start for its text to end at `end`. */
function screenTopEndingAt(end) {
  const { top, bottom } = readingWindow();
  const start = end - (bottom - top);
  if (start <= firstBoxTop(chapterBody(), -Infinity)) return top - readerScroller().scrollTop;
  const gap = gapBelow(start);
  const lineTop = skipBlank(gap);
  if (lineTop < end - MIN_ADVANCE_PX) return lineTop;
  // One block fills the screen: show all of it if it fits, otherwise its last slice
  const blockTop = gapAbove(start);
  return gap - blockTop <= bottom - top + EDGE_SLACK_PX ? blockTop : start + SLICE_OVERLAP_PX;
}

/** Where the previous screen starts, or null when this one shows the start. @returns {number | null} */
export function previousScreenTop() {
  const { top } = readingWindow();
  const isAtStart = readerScroller().scrollTop <= EDGE_SLACK_PX || firstBoxTop(chapterBody(), -Infinity) >= top - EDGE_SLACK_PX;
  return isAtStart ? null : screenTopEndingAt(top);
}

export function lastScreenTop() {
  return screenTopEndingAt(contentBottom());
}

/** The start of the line or image that the top of the window runs through. */
export function wholeLineTop() {
  return gapAbove(readingWindow().top);
}

/** Bottom of the lowest line or image that starts above `y`; `best` is the lowest one found so far. */
function lastBoxBottomAbove(node, y, best = -Infinity) {
  if (node.nodeType === Node.TEXT_NODE) {
    return Math.max(best, ...lineBoxes(node).filter(box => box.top < y - EDGE_SLACK_PX).map(box => box.bottom));
  }
  if (!(node instanceof Element) || node.matches(INVISIBLE)) return best;
  const rect = node.getBoundingClientRect();
  if ((rect.top >= y - EDGE_SLACK_PX || rect.bottom <= best) && hasOwnBox(node)) return best;
  if (node.matches(UNBREAKABLE)) return Math.max(best, rect.bottom);
  return Array.from(node.childNodes).reduce((bottom, child) => lastBoxBottomAbove(child, y, bottom), best);
}

/**
 * Height at the bottom of the window that has to be covered: the line that does not fit (it opens the next screen),
 * with the blank above it, where the border or the letter tops of that line would still show.
 */
export function cutLineHeight() {
  const { top, bottom } = readingWindow();
  const gap = gapAbove(bottom);
  if (gap <= top + MIN_ADVANCE_PX || gap >= bottom - EDGE_SLACK_PX) return 0;
  return bottom - Math.min(gap, lastBoxBottomAbove(chapterBody(), gap) + LINE_FOOT_PX);
}

export function scrollToTopOfWindow(y) {
  readerScroller().scrollTop += y - readingWindow().top;
}

// ==================== The place being read, kept when the layout around it changes ====================

function characterRect(node, offset) {
  const range = document.createRange();
  range.setStart(node, offset);
  range.setEnd(node, Math.min(offset + 1, node.length));
  return range.getBoundingClientRect();
}

/** The first character of `textNode` that is below `y` (its lines run downwards, so halving finds it). */
function firstOffsetBelow(textNode, y) {
  let low = 0;
  let high = textNode.length - 1;
  while (low < high) {
    let middle = Math.floor((low + high) / 2);
    // Collapsed blanks have no box and say nothing about where they are
    while (middle < high && !characterRect(textNode, middle).height) middle += 1;
    if (middle < high && letterBox(characterRect(textNode, middle)).bottom <= y + EDGE_SLACK_PX) low = middle + 1;
    else high = Math.min(middle, high - 1);
  }
  return low;
}

/** @returns {Place | null} */
function firstPlaceBelow(node, y) {
  if (node.nodeType === Node.TEXT_NODE) {
    const boxes = lineBoxes(node);
    const isBelow = boxes.length && boxes[boxes.length - 1].bottom > y + EDGE_SLACK_PX;
    return isBelow ? { node, offset: firstOffsetBelow(node, y) } : null;
  }
  if (!(node instanceof Element) || node.matches(INVISIBLE)) return null;
  if (node.getBoundingClientRect().bottom <= y + EDGE_SLACK_PX && hasOwnBox(node)) return null;
  if (node.matches(UNBREAKABLE)) return { node, offset: 0 };
  for (const child of node.childNodes) {
    const place = firstPlaceBelow(child, y);
    if (place) return place;
  }
  return null;
}

/** The first line or image that reaches below `y`. @returns {Place | null} */
export function placeBelow(y) {
  return firstPlaceBelow(chapterBody(), y);
}

/** The first line or image on the screen. @returns {Place | null} */
export function placeBeingRead() {
  return placeBelow(readingWindow().top);
}

/** @param {Place} place */
export function placeTop(place) {
  return place.node instanceof Element
    ? place.node.getBoundingClientRect().top
    : letterBox(characterRect(place.node, place.offset)).top;
}

// ==================== Position in the chapter, saved with the reading progress ====================

/** The scrollTop at which the chapter's last screen shows. */
export function chapterScrollSpan() {
  const scroller = readerScroller();
  // The e-ink reader has blank room under the chapter so that its last lines can move to the top; that is not text
  if (isEinkMode()) return scroller.scrollTop + contentBottom() - readingWindow().bottom;
  return scroller.scrollHeight - scroller.clientHeight;
}

/** 0 at the chapter's start, 1 on its last screen. */
export function chapterOffset() {
  const span = chapterScrollSpan();
  return span > 0 ? Math.min(1, Math.max(0, readerScroller().scrollTop / span)) : 0;
}
