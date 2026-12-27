// The book on screen, kept across restarts: an e-reader may close the app as soon as another one is opened.
// Only the book id is kept here; the saved chapter and position come with the book, online and offline.
import { readerHooks } from './reader_hooks.js';
import { isEinkMode, readerState } from './state.js';

const OPEN_BOOK_KEY = 'lib_reader_open_book';

function savedOpenBook() {
  try { return Number(localStorage.getItem(OPEN_BOOK_KEY)) || null; } catch (e) { console.warn('open book not read', e); return null; }
}

/** Call it once the book has loaded; a book closed or replaced in the meantime is left out. */
export function rememberOpenBook(bookId) {
  if (!readerState.isOpen || readerState.bookId !== bookId) return;
  try { localStorage.setItem(OPEN_BOOK_KEY, String(bookId)); } catch (e) { console.warn('open book not saved', e); }
}

export function forgetOpenBook() {
  try { localStorage.removeItem(OPEN_BOOK_KEY); } catch (e) { console.warn('open book not cleared', e); }
}

/** Reopens the book left open in e-ink mode; a book that cannot be read any more leaves the shelf on screen. */
export async function restoreOpenBook() {
  if (!isEinkMode()) return;  // phones and browser tabs still start on their first page
  const bookId = savedOpenBook();
  if (!bookId) return;
  // Remembered again once it has loaded, so a book that crashes the page is tried only once
  forgetOpenBook();
  await readerHooks.openOnlineReader(bookId);
  const hasLoaded = savedOpenBook() === bookId;
  if (!hasLoaded && readerState.isOpen && readerState.bookId === bookId) readerHooks.closeOnlineReader();
}
