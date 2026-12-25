// E-ink reading, control: the reader turns whole screens at once instead of scrolling (docs/designs/eink-mode.md).
import {
  cutLineHeight, lastScreenTop, nextScreenTop, placeBeingRead, placeTop, previousScreenTop, readerScroller,
  readingWindow, scrollToTopOfWindow, wholeLineTop,
} from './eink_page.js';
import { isEinkMode, readerState } from './state.js';
import { onPdfViewScroll } from './reader_pdf_view.js';
import { setMobileChrome } from './reader_prefs.js';
import { stepReaderChapter } from './reader_toc.js';
import { showMobileNotice } from './utils.js';

const TAP_ZONE_SHARE = 1 / 3;
const TURN_HAND_KEY = 'lib_reader_eink_hand';
const MIN_SWIPE_PX = 40;
const MAX_SWIPE_MS = 700;
const MOVED_PX = 1;

/** The first line or image on the screen, how far below the window's top it sits, and the scrollTop it belongs to. */
/** @type {import('./eink_page.js').Place | null} */
let place = null;
let placeDistance = 0;
let settledScrollTop = -1;
// Entered from the chapter after it: images that load late must not push the last lines off the screen
let isAtChapterEnd = false;
let isTurning = false;
let hadSelectionAtTouch = false;

function isReading() {
  return isEinkMode() && readerState.isOpen;
}

function hasSelection() {
  const selection = window.getSelection();
  return Boolean(selection && !selection.isCollapsed);
}

/** Covers the line that does not fit and remembers the place. Runs after every jump. */
function settleScreen() {
  document.getElementById('m-line-mask').style.height = `${cutLineHeight()}px`;
  place = placeBeingRead();
  placeDistance = place ? placeTop(place) - readingWindow().top : 0;
  settledScrollTop = readerScroller().scrollTop;
  if (readerState.mode === 'pdf') onPdfViewScroll();  // before the status line reads the page number
}

function showScreenFrom(top) {
  scrollToTopOfWindow(top);
  settleScreen();
}

/** An image loaded, the font changed or a translation arrived: the same words stay at the top of the screen. */
function onLayoutChange() {
  if (!isReading()) return;
  if (isAtChapterEnd) scrollToTopOfWindow(lastScreenTop());
  else if (settledScrollTop > 0 && place && place.node.isConnected) returnToPlace();
  settleScreen();
}

function returnToPlace() {
  scrollToTopOfWindow(placeTop(place) - placeDistance);
  const isLineCut = readingWindow().top - wholeLineTop() > MOVED_PX;
  if (isLineCut && place.node instanceof Text) scrollToTopOfWindow(placeTop(place));
}

/** After a jump to a chapter position or heading, which can land in the middle of a line. */
function onJump() {
  const isOwnScroll = Math.abs(readerScroller().scrollTop - settledScrollTop) <= MOVED_PX;
  if (!isReading() || isTurning || isOwnScroll) return;
  isAtChapterEnd = false;
  showScreenFrom(wholeLineTop());
}

/** After a change of layout that already put the right paragraph at the top. */
export function showWholeLines() {
  showScreenFrom(wholeLineTop());
}

async function openNeighbourChapter(step) {
  const target = readerState.currentChapter + step;
  if (readerState.mode === 'pdf' || target < 0 || target >= readerState.totalChapters) {
    showMobileNotice(step > 0 ? '已经是最后一页' : '已经是第一页');
    return;
  }
  place = null;
  await stepReaderChapter(step);
  if (step < 0) {
    isAtChapterEnd = true;
    showScreenFrom(lastScreenTop());
  } else {
    settleScreen();
  }
}

/** Turns one screen: 1 forward, -1 back. Past the end of a chapter it opens the neighbouring one. */
export async function turnScreen(step) {
  if (!isReading() || isTurning) return;
  isTurning = true;
  isAtChapterEnd = false;
  try {
    setMobileChrome(false);
    const top = step > 0 ? nextScreenTop() : previousScreenTop();
    if (top === null) await openNeighbourChapter(step);
    else showScreenFrom(top);
  } finally {
    isTurning = false;
  }
}

/** Tapping beside selected text drops the selection before the click arrives; that tap must not also turn the screen. */
export function isDroppingSelection() {
  return isEinkMode() && hadSelectionAtTouch;
}

/** The hand that holds the reader; its side of the screen turns forward. @returns {'left' | 'right'} */
export function pageTurnHand() {
  return localStorage.getItem(TURN_HAND_KEY) === 'left' ? 'left' : 'right';
}

/** @param {'left' | 'right'} hand */
export function setPageTurnHand(hand) {
  localStorage.setItem(TURN_HAND_KEY, hand);
}

/** What a tap at `x` does: -1 back, 1 forward, 0 the bars. */
export function tapStep(x) {
  const rightSideStep = pageTurnHand() === 'right' ? 1 : -1;
  if (x < window.innerWidth * TAP_ZONE_SHARE) return -rightSideStep;
  return x > window.innerWidth * (1 - TAP_ZONE_SHARE) ? rightSideStep : 0;
}

function bindSwipe(scroller) {
  /** @type {{ x: number, y: number, at: number } | null} */
  let start = null;
  scroller.addEventListener('touchstart', event => {
    hadSelectionAtTouch = hasSelection();
    start = isReading() && event.touches.length === 1
      ? { x: event.touches[0].clientX, y: event.touches[0].clientY, at: Date.now() } : null;
  }, { passive: true });
  scroller.addEventListener('touchend', event => {
    if (!start) return;
    const dx = event.changedTouches[0].clientX - start.x;
    const dy = event.changedTouches[0].clientY - start.y;
    const isQuick = Date.now() - start.at <= MAX_SWIPE_MS;
    start = null;
    const distance = Math.abs(dx) > Math.abs(dy) ? dx : dy;
    if (!isQuick || Math.abs(distance) < MIN_SWIPE_PX || hasSelection()) return;
    turnScreen(distance < 0 ? 1 : -1);
  }, { passive: true });
}

/** The app takes the volume and page keys only while a book is open. */
function reportReaderToApp(overlay) {
  let isOpen = false;
  new MutationObserver(() => {
    if (!isEinkMode() || overlay.classList.contains('open') === isOpen) return;
    isOpen = !isOpen;
    window.webkit?.messageHandlers?.library?.postMessage({ action: isOpen ? 'readerOpen' : 'readerClose' });
  }).observe(overlay, { attributes: true, attributeFilter: ['class'] });
}

/** Everything here stays idle while the mode is off, so the switch works without a reload. */
export function initEinkReader() {
  const scroller = readerScroller();
  bindSwipe(scroller);
  scroller.addEventListener('scroll', onJump, { passive: true });
  window.addEventListener('resize', onLayoutChange);
  if (window.ResizeObserver) new ResizeObserver(onLayoutChange).observe(document.getElementById('reader-article-body'));
  reportReaderToApp(document.getElementById('immersive-reader-overlay'));
  window.libraryAppTurnPage = turnScreen;
}
