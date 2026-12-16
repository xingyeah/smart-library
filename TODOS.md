# TODOS

## Daily Briefing — Deferred Post-v1 Enhancements

### Cross-day Topic Thread Aggregation & Weekly Cognitive Diff Log

**What:** Automatically group recurring daily briefing topics by `thread_key` across days and generate a weekly narrative diff showing how perspectives evolved.

**Why:** Once users read Daily Briefings for 2–4 weeks, isolated daily cards miss longer multi-week arcs (e.g., AI regulation, monetary policy shifts) where synthesis compounds most.

**Context:** Deferred from Daily Briefing v1 (`docs/designs/daily-briefing.md`). `daily_briefings.thread_key` column is already reserved in `_migrate_v14` (`backend/migrations.py`) so Phase 2 aggregation needs zero schema rewrite. Start in `backend/briefing/select.py` and add `/api/briefing/threads`.

**Effort:** M
**Priority:** P3
**Depends on:** Daily Briefing C1–C3 shipped and 2+ weeks of `daily_briefings` telemetry

---

### OPML Bulk Import & Export for Dual-Pool Feeds

**What:** Add OPML XML import/export endpoints and UI controls to batch-migrate existing RSS subscriptions into `public` or `interest` pools.

**Why:** Power users with 50+ curated RSS sources in Reeder/Feedly face manual friction when adding feeds one by one via `POST /api/briefing/feeds`.

**Context:** Deferred during CEO Review (`d5`, Principle 3 "Fewer moving parts") in favor of 12 built-in seeds + single-feed add/toggle/delete. Reuse `feeds.py` `http/https` + SSRF private-IP validator cleanly during bulk import.

**Effort:** S
**Priority:** P3
**Depends on:** Daily Briefing C1 (`backend/briefing/feeds.py`)

---

### Per-Feed `min_body_chars` Tuning UI in RSS Drawer

**What:** Expose per-feed `min_body_chars` threshold editing in `frontend/assets/js/briefing_panel.js` & `POST /api/briefing/feeds`.

**Why:** Some niche Chinese/newsletter RSS feeds publish valuable 100-char summaries while English essay feeds need 200+ char filtering; currently tunable only via SQLite or future update.

**Context:** Deferred during DX Review (`Finding 5.1`) to avoid crowding the compact `320px` feed drawer. Column `briefing_feeds.min_body_chars` already exists in `_migrate_v14`.

**Effort:** S
**Priority:** P4
**Depends on:** Daily Briefing C3 (`frontend/assets/js/briefing_panel.js`)

---

## Frontend Design System

### [Done] Establish Formal `DESIGN.md` via `/design-consultation`

**Completed:** 2026-12-17 on `public-main` (`DESIGN.md`, `CLAUDE.md` updated; validated with `gstack-design-md.ts check` / `lint` -> `55 tokens, 0 warnings`).

**What:** Document existing light-mobile (`frontend/assets/css/main.css`) and dark-desktop (`frontend/assets/css/home.css`) tokens, spacing scale, typography, and component primitives into a formal `DESIGN.md`.

**Why:** Current reviews must infer design tokens directly from CSS files; formalizing `DESIGN.md` prevents UI drift as new views (`#view-briefing`, reader refinements) are added.

**Context:** Identified in Design Review Step 0B (`DESIGN.md` absent in repo). Daily Briefing C3 already aligns with `main.css`/`home.css` CSS variables in `frontend/assets/css/briefing.css`. Run `/design-consultation` after Daily Briefing ships.

**Effort:** S
**Priority:** P3
**Depends on:** None
