# TODOS

## Daily Briefing — Deferred Post-v1 Enhancements

### Cross-day Topic Thread Aggregation & Weekly Cognitive Diff Log

**What:** Automatically group recurring daily briefing topics by `thread_key` across days and generate a weekly narrative diff showing how perspectives evolved.

**Why:** Once users read Daily Briefings for 2–4 weeks, isolated daily cards miss longer multi-week arcs (e.g., AI regulation, monetary policy shifts) where synthesis compounds most.

**Context:** Deferred from Daily Briefing v1 (`docs/adr/0006-daily-briefing-dual-pool-and-grounding.md`). `daily_briefings.thread_key` column is already reserved in `_migrate_v14` (`backend/migrations.py`) so Phase 2 aggregation needs zero schema rewrite. Start in `backend/briefing/select.py` and add `/api/briefing/threads`.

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
