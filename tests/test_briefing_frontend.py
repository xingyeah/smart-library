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
            ASSETS / "js" / "briefing_history.js",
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

    def test_hierarchy_dedupes_sources_and_moves_actions_to_bottom(self):
        script = r"""
globalThis.window = { location: { origin: 'http://127.0.0.1:8765' }, matchMedia: () => ({ matches: false }) };
globalThis.document = { addEventListener: () => {} };
globalThis.localStorage = { getItem: () => null };
const m = await import('./frontend/assets/js/briefing_view.js');
const issue = {
  brief_date: '2026-12-17', today: '2026-12-17', spent_cny: 0.16, cap_cny: 1.0,
  slots: [
    { slot_index: 0, slot_type: 'public', topic: 'Lead Topic', payload: { phenomenon: 'Lead Phenomenon', sources: [{ url: 'https://theguardian.com/a', feed_name: 'Guardian' }, { url: 'https://theguardian.com/b', feed_name: 'Guardian' }], books: [] } },
    { slot_index: 1, slot_type: 'interest', topic: 'Digest Topic', payload: { phenomenon: 'Digest Phenomenon', sources: [{ url: 'https://mit.edu/c', feed_name: 'MIT' }], books: [] } },
  ],
};
const html = m.buildCenterHtml(issue, { offline: false, loading: false, loadError: '', isRefreshing: false, archiveDate: null, activeSlotIdx: 0, readSlots: new Set(), noteDraftOpen: null, busyWish: new Set() }, false, false, '2026-12-17', '星期四');
if (html.includes('class="bf-lead"')) { console.error('stale bf-lead block found'); process.exit(2); }
if (html.split('Lead Topic').length - 1 !== 1) { console.error('lead topic duplicated'); process.exit(3); }
if (!html.includes('is-lead') || !html.includes('<h1 class="ledger-title">Lead Topic</h1>')) { console.error('missing lead h1'); process.exit(4); }
if (!html.includes('is-digest') || !html.includes('<h2 class="ledger-title">Digest Topic</h2>')) { console.error('missing digest h2'); process.exit(5); }
if (!html.includes('theguardian.com · Guardian (2篇)')) { console.error('duplicate feed not merged:', html); process.exit(6); }
const ledgerIdx = html.indexOf('class="bf-ledger"'), actionsIdx = html.indexOf('class="bf-bottom-actions"');
if (ledgerIdx < 0 || actionsIdx < ledgerIdx) { console.error('bottom actions not below ledger'); process.exit(7); }
if (!html.includes('openBriefingHistory()')) { console.error('missing history list entry'); process.exit(9); }

const staleIssue = {
  ...issue,
  feedback: { '0': { topic: 'Old Topic', signal: 'shallow', note: 'stale note from old topic' } },
};
const staleHtml = m.buildCenterHtml(staleIssue, { offline: false, loading: false, loadError: '', isRefreshing: false, archiveDate: null, activeSlotIdx: 0, readSlots: new Set(), noteDraftOpen: null, busyWish: new Set() }, false, false, '2026-12-17', '星期四');
if (staleHtml.includes('stale note from old topic') || staleHtml.includes('bf-fb-btn active')) { console.error('stale feedback leaked across topics'); process.exit(8); }

const dosHtml = m.buildDossierBodyHtml(issue, 1, false, { expandedAnchors: new Set(), busyWish: new Set() });
if (!dosHtml.includes('当前联动 · §02 · Digest Topic')) { console.error('missing dossier slot badge:', dosHtml); process.exit(10); }
if (!dosHtml.includes('regroundBriefingSlot(1)') || !html.includes('regroundBriefingSlot(0)')) { console.error('missing dual reground triggers'); process.exit(12); }

const updatedIssue = {
  ...issue,
  slots: [
    {
      slot_index: 0, slot_type: 'public', topic: 'Updated Book Topic',
      payload: {
        phenomenon: 'P',
        books: [{ book_id: 42, title: 'Book Forty Two', author: 'Author', why: 'Old why', summary_updated: true, live_summary: 'Fresh summary from modal' }],
      },
    },
  ],
};
const updDos = m.buildDossierBodyHtml(updatedIssue, 0, false, { expandedAnchors: new Set(), busyWish: new Set(), busyReground: new Set([0]) });
if (!updDos.includes('馆藏简介已更新') || !updDos.includes('Fresh summary from modal') || !updDos.includes('配书中…')) {
  console.error('missing summary_updated or busy reground badge:', updDos);
  process.exit(13);
}
const biIssue = {
  ...issue,
  slots: [
    {
      slot_index: 0, slot_type: 'public', topic: '中文议题',
      payload: {
        phenomenon: '现象描述',
        books: [{ book_id: 9, title: '核物理入门 (Basic Nuclear Physics)', author: 'Heyde', why: '理由', chapter_hint: 'Chapter 1 English Only', book_anchor: 'Raw English anchor', source_anchor: 'Raw English source' }],
        missing_books: [{ title_zh: '蒙特卡洛方法', title_en: 'Monte Carlo Methods', author: 'Gentle', why: '缺书理由' }],
      },
    },
  ],
};
const biDos = m.buildDossierBodyHtml(biIssue, 0, false, { expandedAnchors: new Set(), busyWish: new Set() });
if (biDos.includes('Basic Nuclear Physics') || biDos.includes('Chapter 1 English Only') || biDos.includes('Raw English anchor')) {
  console.error('English book title/chapter/anchor leaked into dossier:', biDos);
  process.exit(14);
}
if (!biDos.includes('《核物理入门》') || !biDos.includes('蒙特卡洛方法 (Monte Carlo Methods)')) {
  console.error('Expected zh library title and bilingual missing book title:', biDos);
  process.exit(15);
}
const sciHtml = m.buildLedgerRowHtml(
  { slot_index: 3, slot_type: 'interest', topic: '神经科学实验', payload: { domain: '科学心理', phenomenon: 'P', sources: [], books: [] } },
  {}, false, { activeSlotIdx: 0, readSlots: new Set(), noteDraftOpen: null, busyWish: new Set() }, false
);
if (!sciHtml.includes('dom-science') || !sciHtml.includes('>科学心理<')) {
  console.error('missing domain badge on card:', sciHtml);
  process.exit(16);
}
const threeMissSlot = {
  slot_index: 4, slot_type: 'interest', topic: '地铁艺术基础设施',
  payload: {
    domain: '人文历史艺术', phenomenon: 'P', sources: [], books: [],
    missing_books: [
      { title_zh: '缺书甲', title_en: 'Miss A', author: 'A', why: '理由甲' },
      { title_zh: '缺书乙', title_en: 'Miss B', author: 'B', why: '理由乙' },
      { title_zh: '缺书丙', title_en: 'Miss C', author: 'C', why: '理由丙' },
    ],
  },
};
const missHtml = m.buildLedgerRowHtml(
  threeMissSlot, {}, false, { activeSlotIdx: 4, readSlots: new Set(), noteDraftOpen: null, busyWish: new Set() }, false
);
if (!missHtml.includes('卷宗全部 (3缺)') || !missHtml.includes('《缺书乙 (Miss B)》') || !missHtml.includes('《缺书丙 (Miss C)》')) {
  console.error('multi-missing summary missing in center row:', missHtml);
  process.exit(17);
}
const missDos = m.buildDossierBodyHtml({ slots: [threeMissSlot] }, 4, false, { expandedAnchors: new Set(), busyWish: new Set() });
if (!missDos.includes('缺书甲') || !missDos.includes('缺书乙') || !missDos.includes('缺书丙')) {
  console.error('missing books truncated in dossier:', missDos);
  process.exit(18);
}
const fakeCenter = {
  scrollTop: 320, clientHeight: 600, scrollHeight: 1200,
  getBoundingClientRect: () => ({ top: 64, height: 600 }),
  querySelectorAll: () => [
    { getAttribute: () => '0', getBoundingClientRect: () => ({ top: -180 }) },
    { getAttribute: () => '1', getBoundingClientRect: () => ({ top: 180 }) },
  ],
};
if (m.findVisibleBriefingSlot(fakeCenter) !== 1) { console.error('scroll-spy did not track slot 1'); process.exit(11); }
"""
        proc = subprocess.run(
            ["node", "--input-type=module", "-e", script],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)

    def test_briefing_panel_renders_and_updates_feed_min_body_chars(self) -> None:
        script = r"""
const nodes = {};
const stubEl = id => (nodes[id] ||= { id, innerHTML: '', style: {}, className: '', value: '', disabled: false });
const notices = [];
const posted = [];
let feedMin = 220;
globalThis.window = { location: { origin: 'http://127.0.0.1:8765' }, matchMedia: () => ({ matches: false }) };
globalThis.document = {
  body: { classList: { contains: () => false }, appendChild: el => { if (el.className === 'm-notice') notices.push(el.textContent); } },
  addEventListener: () => {},
  getElementById: id => stubEl(id),
  createElement: () => ({ className: '', textContent: '', remove: () => {} }),
};
globalThis.localStorage = { getItem: () => null };
globalThis.fetch = async (url, opts) => {
  if (url === '/api/briefing/archive') return { ok: true, status: 200, json: async () => ({ available_dates: [] }) };
  if (url === '/api/briefing/memory') return { ok: true, status: 200, json: async () => ({ memory: {} }) };
  if (url === '/api/briefing/feeds' && (!opts || opts.method !== 'POST')) {
    return {
      ok: true, status: 200,
      json: async () => ({
        feeds: [{ id: 7, name: 'Test Feed', url: 'https://example.com/rss', pool: 'interest', category: 'AI工程科技', min_body_chars: feedMin, is_enabled: 1, is_builtin: 0 }],
        proxy_configured: false, gmail_configured: false, gmail_email_masked: '',
      }),
    };
  }
  if (url === '/api/briefing/feeds' && opts?.method === 'POST') {
    const body = JSON.parse(opts.body);
    posted.push(body);
    feedMin = body.min_body_chars;
    return { ok: true, status: 200, json: async () => ({ ok: true, feed: { id: 7, min_body_chars: feedMin } }) };
  }
  return { ok: true, status: 200, json: async () => ({}) };
};
const panel = await import('./frontend/assets/js/briefing_panel.js');
await panel.renderBriefingPanel(null);
const html = stubEl('briefing-panel-body').innerHTML;
if (!html.includes('id="bf-feed-min-7"') || !html.includes('step="1"') || !html.includes('novalidate') || !html.includes('value="220"')) {
  console.error('missing min_body_chars input contract:', html);
  process.exit(2);
}
if (!html.includes('aria-label="Test Feed 最短正文字数"') || !html.includes('briefingUpdateFeedMinChars(event, 7)')) {
  console.error('missing a11y/form handler:', html);
  process.exit(3);
}
let prevented = false;
const fakeEvent = { preventDefault: () => { prevented = true; } };
for (const bad of ['', '40', '2001', '125.5']) {
  stubEl('bf-feed-min-7').value = bad;
  await panel.briefingUpdateFeedMinChars(fakeEvent, 7);
}
if (!prevented || posted.length !== 0 || !notices.some(n => String(n).includes('50–2000'))) {
  console.error('invalid values should not post:', posted, notices, prevented);
  process.exit(4);
}
stubEl('bf-feed-min-7').value = '125';
await panel.briefingUpdateFeedMinChars(fakeEvent, 7);
if (posted.length !== 1 || posted[0].action !== 'update_min_chars' || posted[0].id !== 7 || posted[0].min_body_chars !== 125) {
  console.error('unexpected post payload:', posted);
  process.exit(5);
}
if (!stubEl('briefing-panel-body').innerHTML.includes('value="125"') || stubEl('bf-feed-min-7').disabled !== false) {
  console.error('panel did not refresh with 125 or left input disabled');
  process.exit(6);
}
"""
        proc = subprocess.run(
            ["node", "--input-type=module", "-e", script],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        main_src = (ROOT / "frontend" / "assets" / "js" / "main.js").read_text(encoding="utf-8")
        self.assertIn("briefingUpdateFeedMinChars", main_src)


if __name__ == "__main__":
    unittest.main()
