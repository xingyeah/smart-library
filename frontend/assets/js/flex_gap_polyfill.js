// WebViews before Chrome 84 ignore `gap` on flex containers, so a row of covers and text or a column of lines
// touches. This reads each flex container's computed gap and writes the matching margins on its children,
// only where the author left that margin at 0. Browsers that support flex gap never run any of it.

const FLEX_DISPLAYS = new Set(['flex', 'inline-flex']);
const RESCAN_DELAY_MS = 200;

/** @typedef {'marginLeft' | 'marginRight' | 'marginTop' | 'marginBottom'} MarginSide */

/** The px each margin this script wrote, so a later pass can tell its margins from the author's. */
const written = /** @type {WeakMap<Element, Map<string, number>>} */ (new WeakMap());

function supportsFlexGap() {
  const probe = document.createElement('div');
  probe.style.cssText = 'display:flex;flex-direction:column;row-gap:1px;position:absolute;visibility:hidden';
  probe.append(document.createElement('div'), document.createElement('div'));
  document.body.appendChild(probe);
  const isSupported = probe.scrollHeight === 1;
  probe.remove();
  return isSupported;
}

/**
 * Writes `px` on one side of `child`, unless the author set a margin there (not 0, not one of ours).
 * @param {HTMLElement} child
 * @param {MarginSide} side
 * @param {number} px
 */
function setMargin(child, side, px) {
  const mine = written.get(child) || new Map();
  const current = parseFloat(getComputedStyle(child)[side]) || 0;
  if (current !== 0 && current !== mine.get(side)) return;
  child.style[side] = `${px}px`;
  mine.set(side, px);
  written.set(child, mine);
}

/** @param {Element} child */
function takesPartInLayout(child) {
  const { display, position } = getComputedStyle(child);
  return display !== 'none' && position !== 'absolute' && position !== 'fixed';
}

/** @param {Element} container */
function applyGap(container) {
  const style = getComputedStyle(container);
  if (!FLEX_DISPLAYS.has(style.display)) return;
  const columnGap = parseFloat(style.columnGap) || 0;
  const rowGap = parseFloat(style.rowGap) || 0;
  if (!columnGap && !rowGap) return;

  const isRow = style.flexDirection.startsWith('row');
  const isWrapping = style.flexWrap !== 'nowrap';
  const children = /** @type {HTMLElement[]} */ (Array.from(container.children)).filter(takesPartInLayout);
  children.forEach((child, index) => {
    if (isWrapping) {
      // A wrapped line's last item keeps a trailing margin; finding where each line breaks would cost a reflow
      // per container, and a negative container margin would widen the page past the viewport on these WebViews
      setMargin(child, 'marginRight', columnGap);
      setMargin(child, 'marginBottom', rowGap);
    } else if (index > 0) {
      setMargin(child, isRow ? 'marginLeft' : 'marginTop', isRow ? columnGap : rowGap);
    }
  });
}

/** @param {Element} root */
function applyTree(root) {
  applyGap(root);
  root.querySelectorAll('*').forEach(applyGap);
}

/** Called once at start; does nothing when the browser lays out flex gap itself. */
export function installFlexGapPolyfill() {
  if (supportsFlexGap()) return;

  const deepRoots = new Set();
  const shallowRoots = new Set();
  let isScheduled = false;
  const flush = () => {
    isScheduled = false;
    shallowRoots.forEach((el) => el.isConnected && applyGap(el));
    deepRoots.forEach((el) => el.isConnected && applyTree(el));
    shallowRoots.clear();
    deepRoots.clear();
  };
  const schedule = () => {
    if (isScheduled) return;
    isScheduled = true;
    requestAnimationFrame(flush);
  };

  new MutationObserver((records) => {
    for (const record of records) {
      if (record.type === 'attributes') deepRoots.add(record.target);
      else {
        shallowRoots.add(record.target);
        record.addedNodes.forEach((node) => node.nodeType === 1 && deepRoots.add(node));
      }
    }
    schedule();
  }).observe(document.documentElement, {
    childList: true, subtree: true, attributes: true, attributeFilter: ['class', 'hidden'],
  });

  // A resize can switch media queries, which changes gaps and directions everywhere
  let resizeTimer = 0;
  window.addEventListener('resize', () => {
    clearTimeout(resizeTimer);
    resizeTimer = window.setTimeout(() => applyTree(document.documentElement), RESCAN_DELAY_MS);
  });
  applyTree(document.documentElement);
}
