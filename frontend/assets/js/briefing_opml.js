// OPML export/import controls for the Daily Briefing RSS drawer.
import { showMobileNotice } from './utils.js';

export function opmlControlsHtml() {
  return `<div style="display:flex;gap:6px;margin-top:8px;">
    <a class="btn" href="/api/briefing/feeds/opml" download="briefing-feeds.opml" style="flex:1;justify-content:center;font-size:12px;text-decoration:none;">导出 OPML</a>
    <label class="btn" style="flex:1;justify-content:center;font-size:12px;cursor:pointer;">导入 OPML<input type="file" accept=".opml,.xml,text/xml" style="display:none;" onchange="briefingImportOpml(this)" /></label>
  </div>`;
}

/** @param {HTMLInputElement} inputEl */
export async function briefingImportOpml(inputEl) {
  const file = inputEl?.files?.[0];
  if (!file) return;
  try {
    const opml = await file.text();
    const poolEl = /** @type {HTMLSelectElement | null} */ (document.getElementById('bf-feed-pool'));
    const resp = await fetch('/api/briefing/feeds', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'import_opml', opml, pool: poolEl?.value || 'interest' }),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error([data.title, data.detail].filter(Boolean).join(' · ') || `导入失败 (${resp.status})`);
    const failedCount = Array.isArray(data.failed) ? data.failed.length : 0;
    showMobileNotice(`OPML 已导入 ${data.imported || 0} 个，跳过重复 ${data.skipped || 0} 个${failedCount ? `，失败 ${failedCount} 个` : ''}`);
  } catch (err) {
    showMobileNotice(/** @type {Error} */ (err).message);
  } finally {
    inputEl.value = '';
  }
}
