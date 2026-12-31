import { MOBILE_QUERY, appState, pdfState, readerState, shelfFilters } from './state.js';
import { escapeHtml } from './utils.js';
import { aiRerankOn, loadStats, setAiRerank } from './api.js';
import {
  bindShelfSearchIme, clearShelfFilters, clearShelfGroup, clearShelfSearch, debounceShelfSearch, fetchShelfIds,
  initMobileShelf, loadMoreShelfBooks, loadShelfBooks, resetShelfFilters, showReadingShelf, switchTab,
  toggleLangFilter, toggleShelfFilter, updateShelfSearchClear,
} from './shelf.js';
import {
  applyHomeBatch, clearHomeChecks, deleteHomeChecked, initDesktopHome, cycleHomeView, saveCategoryOpen, selectHomeRow, showRecentlyOpened, toggleHomeCheck, toggleHomeNav,
  toggleHomePageChecks,
} from './home.js';
import { hideCommandSuggest, loadCommandHistory, onCommandKey, renderCommandSuggest, runCommandSuggest } from './home_command.js';
import { initBackStack } from './back_stack.js';
import { initTabSwipe } from './tab_swipe.js';
import { deleteBooks } from './book_batch_delete.js';
import {
  askTonight, loadTonightView, moreTonight, runTonightPreset, runTonightHistory, deleteTonightHistory,
  nextTonightSearch, restartTonightSearch,
} from './tonight.js';
import { loadInterestView, saveInterestConfig, showExploreRatio } from './recommend.js';
import {
  loadConflicts, loadMismergedBooks, resolveConflict, rollbackRun, startOrganize,
  triggerBatchSplitMismerged, triggerSplitSingleBook,
} from './organize.js';
import {
  acceptProposedTitle, closeBookModal, openBookDialog, openBookModal, saveBookMeta, setModalUserRating,
  toggleModalFavorite, toggleModalWant, triggerAiRefresh, triggerDeleteBook, triggerSplitFromModal,
} from './book_modal.js';
import { initPdfLongPress, openPdfPageTextSheet } from './reader_pdf.js';
import {
  clearTransHistory, copyDrawerCurrent, executeDrawerTranslate, getTransEngine, hideReaderTransPopover,
  initReaderSelectionHandler, onTransEngineChange, reselectHistoryItem, speakDrawerCurrent,
  speakEnglishText, toggleReaderTransDrawer,
} from './reader_translate.js';
import { closeOnlineReader, openOnlineReader } from './reader.js';
import {
  applyPdfSplitShare, copyPdfPageTrans, initPdfSplitDrag, savedPdfSplitShare, speakPdfPage,
  toggleBilingualMode,
} from './reader_bilingual.js';
import { toggleTransOnly } from './reader_trans_only.js';
import {
  mobileOpenTransDrawer, mobileToggleBilingual, onMobileReaderScroll, onMobileReaderTap, openMobileSheet,
  openInKoreader, previewMobileChapter, renderMobileFontSheet, renderMobileProgressSheet, toggleMobileMenu,
} from './reader_mobile.js';
import {
  adjustPdfZoom, alignAllPdfTransBlocks, loadPdfPageText, scrollToPdfPage, setPdfPageFit, setPdfZoomFitWidth,
} from './reader_pdf_view.js';
import {
  flushReaderProgress, migrateLocalReaderProgress, onReaderScrollProgress,
} from './reader_progress.js';
import {
  filterReaderToc, navigateReaderChapter, onReaderTocClick, scrollToReaderAnchor, stepReaderChapter,
} from './reader_toc.js';
import { initEinkReader, setPageTurnHand } from './reader_eink.js';
import { restoreOpenBook } from './reader_restore.js';
import { cycleReadingStatus, toggleFavorite } from './shelf_actions.js';
import { closeShelfSheet, openShelfSheet, pickShelfSort } from './shelf_sheets.js';
import { exitAuthorFilter, showAuthorBooks } from './shelf_author.js';
import {
  adjustReaderFontSize, closeMobileMenu, closeMobileSheets, setMobileChrome, setReaderFont,
  setReaderLineHeight, setReaderTheme, toggleReaderSidebar, toggleReaderWidth,
} from './reader_prefs.js';
import {
  addBriefingWishlist, copyBriefingMarkdown, loadBriefingView, onBriefingCenterScroll, openBriefingBook, openBriefingDossier,
  refreshBriefing, regroundBriefingSlot, selectBriefingSlot, stopBriefingPolling, submitBriefingFeedback,
  switchBriefingRailTab, toggleBriefingAnchor, toggleBriefingBookWant,
  toggleBriefingDrawer, toggleBriefingRead,
} from './briefing.js';
import {
  briefingAddFeed, briefingAddGmail, briefingBackToday, briefingDeleteFeed, briefingReconcileWishlist, briefingResetMemory,
  briefingSaveMemory, briefingSelectArchive, briefingTestGmail, briefingToggleFeed, briefingUpdateFeedMinChars,
} from './briefing_panel.js';
import { briefingImportOpml } from './briefing_opml.js';
import {
  closeBriefingHistory, openBriefingHistory, openHistoryRun, setBriefingHistoryFilter,
} from './briefing_history.js';
import { installFlexGapPolyfill } from './flex_gap_polyfill.js';

installFlexGapPolyfill();

export function postToLibraryApp(message) {
  window.webkit.messageHandlers.library.postMessage(message);
}

export function toggleAppOfflineCopy(bookId) {
  document.getElementById('detail-more-menu').classList.add('hidden');
  postToLibraryApp({ action: window.libraryAppOffline.has(bookId) ? 'remove' : 'download', bookId });
}

export function initLibraryAppHooks() {
  if (!window.libraryAppOffline) return;
  const btn = document.createElement('button');
  btn.className = 'nav-tab';
  btn.textContent = 'App 设置';
  btn.onclick = () => postToLibraryApp({ action: 'settings' });
  document.querySelector('.nav-tabs').appendChild(btn);
  if (window.libraryAppIsOffline) libraryAppSetOffline(true);
  postToLibraryApp({ action: 'ready' });
}

// Called by the iPhone app whenever the server becomes unreachable or reachable again. Offline only the shelf
// works (answered from the phone's cache), so the shelf is shown and refreshed; back online it reloads.
export function libraryAppSetOffline(isOffline) {
  if (document.body.classList.contains('app-offline') === isOffline) return;
  document.body.classList.toggle('app-offline', isOffline);
  if (!isOffline) {
    loadStats();
    loadShelfBooks(1);
    return;
  }
  const note = '离线 · 只显示本机缓存的书';
  document.getElementById('top-subtitle').innerText = note;
  stopBriefingPolling();
  if (appState.currentTab === 'shelf') loadShelfBooks(1);
  else switchTab('shelf');
}

// Expose inline HTML event handlers and shared state objects to global scope
Object.assign(window, {
  appState, shelfFilters, readerState, pdfState,
  escapeHtml, setAiRerank, toggleLangFilter, switchTab, loadStats,
  resetShelfFilters, debounceShelfSearch, toggleFavorite, cycleReadingStatus,
  toggleShelfFilter, clearShelfFilters, clearShelfGroup, updateShelfSearchClear, clearShelfSearch,
  selectHomeRow, toggleHomeCheck, toggleHomePageChecks, clearHomeChecks, applyHomeBatch, deleteHomeChecked, deleteBooks, saveCategoryOpen, toggleHomeNav,
  cycleHomeView, onCommandKey, renderCommandSuggest, hideCommandSuggest, loadCommandHistory, runCommandSuggest, showRecentlyOpened,
  fetchShelfIds, openBookDialog,
  openShelfSheet, closeShelfSheet, pickShelfSort, loadMoreShelfBooks,
  loadShelfBooks, showReadingShelf,
  loadTonightView, moreTonight, askTonight, runTonightPreset, runTonightHistory, deleteTonightHistory,
  nextTonightSearch, restartTonightSearch, loadInterestView, saveInterestConfig, showExploreRatio,
  startOrganize, loadConflicts, resolveConflict, rollbackRun,
  loadMismergedBooks, triggerSplitSingleBook, triggerBatchSplitMismerged,
  openBookModal, closeBookModal, saveBookMeta, triggerAiRefresh, acceptProposedTitle,
  triggerDeleteBook, triggerSplitFromModal, toggleModalWant, toggleModalFavorite, setModalUserRating,
  openPdfPageTextSheet, loadPdfPageText, scrollToPdfPage, adjustPdfZoom, setPdfPageFit, setPdfZoomFitWidth,
  speakEnglishText, hideReaderTransPopover, toggleReaderTransDrawer,
  executeDrawerTranslate, speakDrawerCurrent, copyDrawerCurrent,
  reselectHistoryItem, clearTransHistory, onTransEngineChange,
  toggleBilingualMode, toggleTransOnly, speakPdfPage, copyPdfPageTrans,
  setMobileChrome, openMobileSheet, closeMobileSheets, renderMobileProgressSheet,
  previewMobileChapter, renderMobileFontSheet, setPageTurnHand, setReaderLineHeight,
  toggleMobileMenu, closeMobileMenu, mobileOpenTransDrawer, mobileToggleBilingual, openInKoreader,
  setReaderTheme, setReaderFont, adjustReaderFontSize, toggleReaderWidth,
  toggleReaderSidebar, closeOnlineReader, filterReaderToc,
  onReaderTocClick, stepReaderChapter, navigateReaderChapter, openOnlineReader, scrollToReaderAnchor,
  toggleAppOfflineCopy, libraryAppSetOffline, showAuthorBooks, exitAuthorFilter,
  loadBriefingView, refreshBriefing, regroundBriefingSlot, toggleBriefingDrawer, copyBriefingMarkdown, openBriefingBook, openBriefingDossier,
  selectBriefingSlot, onBriefingCenterScroll, toggleBriefingRead, switchBriefingRailTab,
  toggleBriefingBookWant, submitBriefingFeedback, addBriefingWishlist,
  toggleBriefingAnchor, briefingSelectArchive, briefingBackToday, briefingAddFeed,
  briefingToggleFeed, briefingUpdateFeedMinChars, briefingDeleteFeed, briefingSaveMemory, briefingResetMemory, briefingReconcileWishlist, briefingAddGmail, briefingTestGmail, briefingImportOpml,
  openBriefingHistory, closeBriefingHistory, setBriefingHistoryFilter, openHistoryRun,
});

// Initial boot
initLibraryAppHooks();
/** @type {HTMLSelectElement} */ (document.getElementById('reader-trans-engine')).value = getTransEngine();
setAiRerank(aiRerankOn());
document.getElementById('reader-main-scroll').addEventListener('scroll', onReaderScrollProgress, { passive: true });
document.getElementById('reader-main-scroll').addEventListener('scroll', onMobileReaderScroll, { passive: true });
document.getElementById('reader-main-scroll').addEventListener('click', onMobileReaderTap);
initEinkReader();
initPdfLongPress();
initPdfSplitDrag();
window.addEventListener('resize', alignAllPdfTransBlocks);
window.addEventListener('resize', () => {
  clearTimeout(appState.splitResizeTimer);
  appState.splitResizeTimer = setTimeout(() => {
    if (readerState.mode === 'pdf' && readerState.isBilingual && savedPdfSplitShare()) applyPdfSplitShare(savedPdfSplitShare());
  }, 250);
});
document.addEventListener('visibilitychange', () => { if (document.hidden) flushReaderProgress(); });
window.addEventListener('beforeunload', stopBriefingPolling);
migrateLocalReaderProgress();
bindShelfSearchIme();
initDesktopHome();
initMobileShelf();
loadStats();
// The phone opens on tonight; the shelf is one tab away
switchTab(window.matchMedia(MOBILE_QUERY).matches ? 'tonight' : 'shelf');
initReaderSelectionHandler();
initBackStack();
initTabSwipe();
restoreOpenBook();
