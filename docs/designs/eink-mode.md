# Design: e-ink mode for the Android app

Status: confirmed in a three-round interview on 2026-12-25, implemented in app version 1.4
Extends: [ADR 0005](../adr/0005-android-webview-shell-and-fetch-bridge-for-post.md). Look and colours: the E-Ink rule in `DESIGN.md`.

## Problem
The Android app scrolls continuously, animates, and uses greys and tints. On an e-ink screen every scroll step and
animation frame is a visible refresh, greys turn into dither, and finger scrolling lags behind the finger.

## Baseline device
iReader Smart 5C: 10.3-inch colour e-ink, Android 11, a system WebView older than Chrome 84 that cannot be
upgraded. No vendor SDK is used, so other Android e-ink readers get the same mode.
Reproduce on the `android11-aosp` emulator (WebView 83.0.4103.120).

## Decisions
| Topic | Decision |
|---|---|
| Scope | The reader is adapted fully. Shelf, tonight and book detail: no animation, high contrast, usable. Briefing and organize are not adapted. |
| Switch | "墨水屏模式" in the native settings page, saved per device, off by default, Android only. |
| Colours | White ground, black text, black hairlines instead of shadows and tinted grounds. Covers and book images keep their colours. The reader's theme picker is hidden. |
| Paging | A turn jumps one screen at once, aligned to whole lines. Left third: back. Right third: forward. Middle third: show or hide the bars. The font sheet has "翻页：左手 / 右手"; left swaps the outer thirds, so the holding hand's side turns forward. Swipes and keys do not change. A swipe turns one screen. Turning past a chapter's end or start opens the neighbouring chapter. |
| Keys | Volume keys and `PAGE_UP` / `PAGE_DOWN` turn screens while the reader is open; elsewhere they keep their normal job. |
| Ghosting | No forced full refresh in this version; the device's own refresh mode handles it. |
| Orientation | Locked to portrait: landscape on a 10-inch screen is wider than 768 px and would get the desktop layout. Android 11 ignores such a lock on a nearly square screen (4:3 is one), so the page is also never wider than 767 dp: turned on its side it keeps the phone layout between white margins. |
| PDF | One whole page per screen, with "适合屏宽" as the alternative. Page images are 1860 px wide instead of 1242. |
| Offline PDF | New downloads store the 1860 px images. A page missing in the wanted width falls back to the other width, so older downloads keep working. |
| Bilingual | EPUB translations are inserted a batch at a time, without a placeholder, and the text at the top of the screen stays where it is. PDF order is page, its translation, next page. |
| Off state | With the switch off, phones, iOS and the desktop look and behave as before. |

## How it works
- **Switch.** `DisplaySettings` (SharedPreferences) holds the flag. The app puts the class `eink` on the page's `<html>`
  before the page's scripts run (`PageScript.kt`) and updates it when the switch changes. Everything in `frontend/`
  hangs on that class: `isEinkMode()` in `state.js` for scripts, `assets/css/eink.css` for styles.
- **Whole lines.** `eink_page.js` looks at the line boxes crossing the edge of the reading window and moves the edge to
  a gap between lines. The first line that does not fit becomes the top of the next screen; until then a white mask
  covers it. A block taller than the screen is stepped through with a small overlap.
- **Staying in place.** After every turn the text at the top of the window is remembered. When the layout changes (an
  image loads, the font size changes, a translation arrives) a `ResizeObserver` puts that text back at the top before
  the next frame is drawn.
- **Images.** A chapter's images load at once instead of lazily, and are never taller than a screen, so nothing moves
  after a turn.
- **Progress.** The saved offset keeps its meaning (0 is the chapter's start, 1 its last screen), so a book moves
  between an e-ink reader and a phone without losing its place.
- **Restart.** E-readers close an app soon after another one is opened. `reader_restore.js` keeps the id of the book on
  screen in `localStorage` and reopens it at the next start; the place comes with the book's saved progress. The id is
  dropped while the book loads, so a book that crashes the page is tried only once.
- **Keys.** The page reports `readerOpen` / `readerClose` to the app. `MainActivity` consumes the page keys only in
  between, and calls `libraryAppTurnPage(step)` in the page.
- **PDF.** Every page container is exactly one screen high, so the same line-gap code turns pages. The title row of a
  page's translation (size, read aloud, copy) is hidden: it would open every translation, and the font sheet has the size.
- **PDF page height.** Page slots get their height from `padding-bottom` instead of `aspect-ratio`, which needs
  Chrome 88 and left every page 0 px high on the baseline device, with the mode on or off.

## Verification
- Unit tests: page keys, the offline width fallback, page image widths on the server.
- `android11-aosp` emulator: 30 turns in a row lose no line and cut no line; chapter changes in both directions; the
  position survives closing and reopening; with the switch off nothing changes.
- On the device itself, by the owner: ghosting, sharpness and speed of a turn. The emulator cannot show these.
