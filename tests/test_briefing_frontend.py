"""Frontend structure, CSS safety, offline polling cleanup, and URL sanitization tests for Daily Briefing."""

import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"
ASSETS = FRONTEND / "assets"


class BriefingFrontendTests(unittest.TestCase):
    def test_briefing_files_stay_under_350_line_budget(self):
        targets = [
            ASSETS / "css" / "briefing.css",
            ASSETS / "js" / "briefing.js",
            ASSETS / "js" / "briefing_panel.js",
            ASSETS / "js" / "briefing_view.js",
        ]
        for path in targets:
            self.assertTrue(path.exists(), f"Missing {path}")
            line_count = len(path.read_text(encoding="utf-8").splitlines())
            self.assertLessEqual(line_count, 350, f"{path.name} exceeded 350 lines ({line_count})")

    def test_briefing_css_safety_offline_and_reduced_motion(self):
        css = (ASSETS / "css" / "briefing.css").read_text(encoding="utf-8")
        self.assertNotRegex(css, re.compile(r"\binset\s*:", re.IGNORECASE))
        self.assertNotIn("#818cf8", css.lower())
        self.assertNotIn("#4f46e5", css.lower())
        self.assertIn(".app-offline #tab-btn-briefing", css)
        self.assertIn(".app-offline #tonight-briefing-capsule", css)
        self.assertIn("prefers-reduced-motion: reduce", css)

    def test_html_and_module_wiring_for_briefing_and_polling_cleanup(self):
        html = (FRONTEND / "index.html").read_text(encoding="utf-8")
        self.assertIn('/assets/css/briefing.css', html)
        self.assertIn('id="tab-btn-briefing"', html)
        self.assertIn('id="tonight-briefing-capsule"', html)
        self.assertIn('id="view-briefing"', html)

        shelf_js = (ASSETS / "js" / "shelf.js").read_text(encoding="utf-8")
        self.assertIn("'briefing'", shelf_js)
        self.assertIn("stopBriefingPolling()", shelf_js)

        main_js = (ASSETS / "js" / "main.js").read_text(encoding="utf-8")
        self.assertIn("stopBriefingPolling", main_js)
        self.assertIn("beforeunload", main_js)

        tonight_js = (ASSETS / "js" / "tonight.js").read_text(encoding="utf-8")
        self.assertIn("tonight-briefing-capsule", tonight_js)

        cmd_js = (ASSETS / "js" / "home_command.js").read_text(encoding="utf-8")
        self.assertIn("['briefing', '早报']", cmd_js)

    def test_safe_href_rejects_javascript_and_data_urls_via_node(self):
        script = (
            "globalThis.window = { location: { origin: 'http://127.0.0.1:8765' }, matchMedia: () => ({ matches: false }) };"
            "globalThis.document = { addEventListener: () => {} };"
            "globalThis.localStorage = { getItem: () => null };"
            "import('./frontend/assets/js/briefing.js').then(m => {"
            "  const cases = ["
            "    m.safeHref('https://www.noemamag.com/post') !== null,"
            "    m.safeHref('http://127.0.0.1:8765/doc') !== null,"
            "    m.safeHref('javascript:alert(1)') === null,"
            "    m.safeHref('data:text/html,hi') === null,"
            "    m.safeHref('vbscript:msgbox(1)') === null,"
            "    m.safeHref('//evil.com/path') === null,"
            "    m.safeHref('https://user:pass@example.com/rss') === null,"
            "    m.safeHref('') === null"
            "  ];"
            "  if (!cases.every(Boolean)) process.exit(1);"
            "});"
        )
        proc = subprocess.run(
            ["node", "--input-type=module", "-e", script],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)

    def test_briefing_archive_race_polling_stop_and_copy_fallback_via_node(self) -> None:
        script = r"""
const nodes = {};
const stubEl = id => (nodes[id] ||= {
  id, innerHTML: '', style: {}, className: '', children: [],
  classList: { toggle: () => {}, contains: () => false },
  querySelector: () => null, contains: () => false,
});
globalThis.window = { location: { origin: 'http://127.0.0.1:8765' }, matchMedia: () => ({ matches: false }) };
const createdEls = [];
const stateStub = { innerHTML: '' };
globalThis.document = {
  body: { classList: { contains: () => false }, appendChild: el => { if (el.className === 'm-notice') notices.push(el.textContent); } },
  activeElement: null,
  addEventListener: () => {},
  getElementById: id => stubEl(id),
  createElement: () => {
    const el = { className: '', textContent: '', value: '', readOnly: false, style: {}, focus: () => {}, select: () => {}, setSelectionRange: () => {}, remove: () => {} };
    createdEls.push(el);
    return el;
  },
  execCommand: () => false,
};
globalThis.localStorage = { getItem: () => null };
Object.defineProperty(globalThis, 'navigator', {
  value: { clipboard: { writeText: async () => { throw new Error('http denied'); } } },
  configurable: true,
});
let resolveToday;
let todayCalls = 0;
let notices = [];
const stateMod = await import('./frontend/assets/js/state.js');
stateMod.appState.currentTab = 'briefing';
globalThis.fetch = async url => {
  if (url === '/api/briefing/today') {
    todayCalls += 1;
    return new Promise(r => { resolveToday = () => r({ ok: true, status: 200, json: async () => ({ today: '2026-12-17', brief_date: '2026-12-17', slots: [{ slot_index: 0, slot_type: 'public', topic: 'Today Topic', payload: { books: [] } }], latest_run: { status: 'running' }, spent_cny: 0.1, cap_cny: 1.0 }) }); });
  }
  if (url.startsWith('/api/briefing/archive?date=')) return { ok: true, status: 200, json: async () => ({ brief_date: '2026-12-16', available_dates: ['2026-12-17', '2026-12-16'], slots: [{ slot_index: 0, slot_type: 'public', topic: 'Archive Topic', payload: { phenomenon: 'old', books: [] } }], spent_cny: 0.05, cap_cny: 1.0 }) };
  return { ok: true, status: 200, json: async () => ({ available_dates: ['2026-12-17', '2026-12-16'] }) };
};
const m = await import('./frontend/assets/js/briefing.js');
const pToday = m.loadBriefingView();
await m.loadBriefingArchiveDate('2026-12-16');
resolveToday();
await pToday;
m.stopBriefingPolling();
if (todayCalls !== 1) { console.error('unexpected today poll calls:', todayCalls); process.exit(4); }
if (!stubEl('bf-center-slot').innerHTML.includes('Archive Topic')) { console.error('archive overwritten'); process.exit(2); }
await m.copyBriefingMarkdown();
if (!notices.some(n => String(n).includes('复制失败'))) { console.error('expected copy failure notice, got:', notices); process.exit(3); }
"""
        proc = subprocess.run(
            ["node", "--input-type=module", "-e", script],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)

    # Regression: ISSUE-001 — offline transition with cached issue must render banner & disable refresh
    # Found by /qa on 2026-12-17
    # Report: .gstack/qa-reports/run-20261217T023029Z/qa-report-127.0.0.1-2026-12-17.md
    def test_offline_with_cached_issue_renders_banner_and_disables_refresh(self):
        script = r"""
globalThis.window = { location: { origin: 'http://127.0.0.1:8765' }, matchMedia: () => ({ matches: false }) };
globalThis.document = { addEventListener: () => {} };
globalThis.localStorage = { getItem: () => null };
const m = await import('./frontend/assets/js/briefing_view.js');
const issue = { brief_date: '2026-12-17', today: '2026-12-17', spent_cny: 0.1, cap_cny: 1.0, slots: [{ slot_index: 0, slot_type: 'public', topic: 'T', payload: { books: [] } }] };
const html = m.buildCenterHtml(issue, { offline: true, loading: false, loadError: '', isRefreshing: false, archiveDate: null, activeSlotIdx: 0, readSlots: new Set(), noteDraftOpen: null, busyWish: new Set() }, false, false, '2026-12-17', '星期四');
if (!html.includes('离线模式')) { console.error('missing offline banner when cached issue present'); process.exit(2); }
if (!/disabled[^>]*onclick="refreshBriefing\(true\)"/.test(html)) { console.error('refresh button not disabled while offline'); process.exit(3); }
"""
        proc = subprocess.run(
            ["node", "--input-type=module", "-e", script],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)


if __name__ == "__main__":
    unittest.main()
