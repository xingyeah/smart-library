# 每日思想早报（Daily Briefing）可执行实施计划（Epic + C1/C2/C3）

Design doc: `docs/designs/daily-briefing.md`
Test plan: `~/.gstack/projects/xingyeah-my-smart-library/kingw-public-main-eng-review-test-plan-20261216-112500.md`
Base branch: `main` (`public-main`)
Target public repo: `xingyeah/smart-library`
Status: **APPROVED** via `/autoplan` Gate (`rec`, 2026-12-16)

## Implementation plan

### Epic 目标与范围边界
新增每日更新一次的「每日思想早报（Daily Briefing）」自动策展栏目：从双池高信噪比 RSS/Atom 源（默认内置中英文种子源 + 可配置 `briefing_proxy`）抽取当下热点与主流媒体方向，强制保持反茧房 `1+1+1` 专题结构（至少 1 个去个性化 `public` 公共议题 + 1–2 个交汇个人阅读轨迹、现有 `user_interest_config` 与早报微反馈记忆的 `interest` 议题），结合 2–3 条概念化中英检索短句驱动 BGE-M3 + FTS5 + `bge-reranker-v2-m3` 匹配本地 2.25 万本藏书并通过后端句级 ID 双向锚点校验（允许 0–1 本留白，命中目录时透出 `chapter_hint`），对缺失英文前沿书通过独立 `briefing_wishlist_path`（默认 `data/briefing_wishlist.md`）按 6 列 Markdown 表格格式闭环联动 `zlibfetch` 并自动比对回写已入库状态。

**Out of Scope**:
- 跨日议题线自动聚合与周度认知变更日志（仅预留 `daily_briefings.thread_key` 字段）。
- 书内章节级全文 RAG 对话、推送通知、邮件简报、TTS 音频。
- OPML 批量导入/导出（首期内置 12 个精选源并支持单源增删，OPML 导入延后）。
- `ios/` / `android/` 原生工程代码改动。
- 早报微反馈反向修改 `user_interest_config`（早报单向读取 `user_interest_config` 与 `skips`，不反向改写基础偏好）。

---

### Child 1 (C1): 数据底座、预算锁、双池 RSS 与 5 段早报生成核心流水线（含 CLI）

1. **SQLite 迁移 (`backend/migrations.py` `_migrate_v14`)**
   - `briefing_feeds` (`id`, `name`, `url UNIQUE`, `pool IN ('public','interest')`, `category`, `min_body_chars DEFAULT 150`, `is_enabled DEFAULT 1`, `is_builtin DEFAULT 0`, `consecutive_failures DEFAULT 0`, `last_fetched_at`, `last_error`, `created_at`)
   - `feed_items` (`id`, `feed_id FK`, `guid`, `title`, `link` 限 `http`/`https`, `published_at` 统一 20 字符 UTC ISO-8601 `_utc_iso`, `body_text`, `content_hash`, `fetched_at`, `UNIQUE(feed_id, guid)`) + `idx_feed_items_pub(published_at, feed_id)`
   - `briefing_runs` (`id`, `brief_date`, `trigger_source IN ('schedule','cli','manual')`, `status IN ('running','ready','failed','cap_reached')`, `degraded_reason`, `lease_owner`, `lease_expires_at` 定宽 UTC ISO-8601, `cost_cny`, `started_at`, `finished_at`) + `idx_briefing_runs_date_status`
   - `daily_briefings` (`id`, `run_id FK`, `brief_date`, `slot_index` 约定 `0=public`, `1..N=interest`, `slot_type IN ('public','interest')`, `topic`, `thread_key`, `payload_json`, `created_at`, `UNIQUE(run_id, slot_index)`) + `idx_daily_briefings_date`
     - `payload_json` 精确 Schema：`{"slot_status": "ready"|"empty_pool", "phenomenon": str, "mechanism": str, "perspectives": [str, ...], "open_question": str, "sources": [{"feed_item_id": int, "title": str, "url": str, "feed_name": str}], "books": [{"book_id": int, "role": str, "why": str, "book_anchor": str, "source_anchor": str, "chapter_hint": str, "is_want": bool}], "missing_books": [{"title_en": str, "title_zh": str, "author": str, "why": str}]}`。
   - `briefing_feedback` (`id`, `brief_date`, `slot_index`, `topic`, `signal IN ('useful','shallow','off_topic')`, `note`, `updated_at`, `UNIQUE(brief_date, slot_index)`)
   - `briefing_memory` (`id=1 CHECK`, `summary_text`, `manual_override`, `last_distilled_at`, `updated_at`, seed row `id=1`)
   - `briefing_wishlist` (`id`, `title_en`, `title_zh`, `author`, `why`, `brief_date`, `topic`, `source_feed`, `zlib_status IN ('verified','not_found','cli_unavailable','zh_local_only','acquired')`, `exported_to_md`, `created_at`)
   - `_migrate_v14` 幂等写入实测可达且去科技同温层后的内置默认双池 12 源（`is_builtin=1`，`INSERT OR IGNORE`）：
     - `public` 池（6 源，聚焦全球政经、人文历史、公共政策，不偏技术圈）：
       1. `The Conversation` (`https://theconversation.com/global/home-page.atom`, `学术公共`, `min_body_chars=200`)
       2. `Noema Magazine` (`https://www.noemamag.com/feed/`, `思想前沿`, `min_body_chars=200`)
       3. `Project Syndicate` (`https://www.project-syndicate.org/rss`, `宏观经济`, `min_body_chars=150`)
       4. `The Guardian World` (`https://www.theguardian.com/world/rss`, `国际评论`, `min_body_chars=200`)
       5. `NPR News` (`https://feeds.npr.org/1001/rss.xml`, `公共新闻`, `min_body_chars=150`)
       6. `FT中文网` (`https://www.ftchinese.com/rss/feed`, `财经商业`, `min_body_chars=80`)
     - `interest` 池（6 源，覆盖科技/科学/认知/效率/深度随笔）：
       7. `MIT Technology Review` (`https://www.technologyreview.com/feed/`, `科技前沿`, `min_body_chars=200`)
       8. `少数派` (`https://sspai.com/feed`, `效率科技`, `min_body_chars=100`)
       9. `阮一峰博客` (`https://www.ruanyifeng.com/blog/atom.xml`, `技术随笔`, `min_body_chars=200`)
       10. `Quanta Magazine` (`https://api.quantamagazine.org/feed/`, `基础科学`, `min_body_chars=200`)
       11. `Astral Codex Ten` (`https://www.astralcodexten.com/feed`, `认知社科`, `min_body_chars=200`)
       12. `Farnam Street` (`https://fs.blog/feed/`, `思维决策`, `min_body_chars=200`)
2. **配置、运行时热读取与预算隔离 (`backend/config.py`, `backend/deepseek_client.py`)**
   - `config.py`: 提供动态运行时读取函数 `get_briefing_proxy()`、`get_briefing_wishlist_path()`（校验路径位于 `BASE_DIR` 内且禁止指向 `.git`、`SOURCE_DIRS` 或收件箱目录）、`get_briefing_schedule_config()`、`get_briefing_cap_cny()`、`get_briefing_model()`（每次运行/请求调用 `load_runtime_config(CONFIG_PATH)`，保持环境变量 `LIBRARY_BRIEFING_PROXY` / `LIBRARY_BRIEFING_WISHLIST_PATH` / `AI_BRIEFING_CAP_CNY` / `LIBRARY_BRIEFING_SCHEDULE_ENABLED` / `LIBRARY_BRIEFING_SCHEDULE_TIME` / `LIBRARY_BRIEFING_MODEL` 优先并回退 `local/config.json` 对应键；`get_briefing_model()` 强校验模型必须在 `_PRICE`/`FLASH_MODEL`/`PRO_MODEL` 白名单内，非法配置快速报错 `400` / exit `2`，修改 `local/config.json` 后无需重启即可在下次重刷生效）。
   - `deepseek_client.py`: `_reserve_spend` 注册 `feature == "briefing"` 为完全独立预算组（与 `DAILY_CAP_CNY` 互不干扰），实时读取 `config.get_briefing_cap_cny()`（默认 `1.0`），`today_cost(("briefing",))` 显式传入 `"briefing"` 元组避免默认读 `CAPPED_FEATURES`；`select.py`/`ground.py` 显式传 `model=config.get_briefing_model()` 与 `feature="briefing"`。单次完整早报固定 1 次 `select` + 串行每非空槽位 1 次 `ground`（1–3 次），共 2–4 次 LLM 调用（目标 `<= ¥0.10/天`）。
3. **核心流水线（`backend/briefing/` 共 7 个文件：`__init__.py`, `feeds.py`, `fetch.py`, `select.py`, `ground.py`, `store.py`, `run_daily.py`；均需 ≤500 行、函数 ≤50 行、嵌套 ≤3 层、公共函数 ≤3 参数、禁止 `except...pass`）**
   - `feeds.py`: 内置 12 种子源、`http`/`https` 协议白名单 + **SSRF 防护校验**（拒绝 `localhost`/`.local` 及解析后属 `is_private`/`is_loopback`/`is_link_local`/`is_reserved` IP）；`is_builtin=1` 源禁止删除（仅可停用）。
   - `fetch.py`:
     - 在抓取前动态调用 `get_briefing_proxy()` 并延迟校验代理仅允许 `http://`/`https://` 且拒绝 `\r\n`（显式允许代理本身为 `127.0.0.1` 回环，但不影响目标 RSS 的 SSRF 拦截）；自定义 `HTTPRedirectHandler`（最多 3 跳），每跳重定向复检 scheme 与解析后非私网 IP；使用 `concurrent.futures.ThreadPoolExecutor(max_workers=5)` 并发抓取各启用源（网络阶段不持 DB 锁），单源 `urllib.request` 读取上限 `2MB`、10s 超时；持久化/返回 `last_error` 前用正则脱敏 URL 中 `userinfo@` 凭据。
     - 解析 RSS 2.0 (`<item>`) 与 Atom (`<entry>`，兼容 `<link rel="alternate" href="..."/>` 与 `<link>text</link>`)，兼容 `content:encoded` / `dc:date`，`<link>` 非 `http`/`https` 置空，用 `html.parser` 剥离 HTML。
     - `guid` 兜底链为 `guid -> link -> content_hash`；抽取 `_utc_iso(dt)` 强制定宽 20 字符 `YYYY-MM-DDTHH:MM:SSZ` 输出，统一解析 `published_at`（不可解析回退 `fetched_at`）。
     - 入库硬底线为 `len(body_text) >= 60`。HTTP 200 且 XML 解析成功（即便 0 条达标）即视为抓取成功：`consecutive_failures = 0` 且清空 `last_error`；失败记 `last_error` 且 `consecutive_failures += 1`（`>=3` 次 UI 标红提示，不自动禁用），并发汇总后由单次短事务批量落盘 `feed_items` 与 `briefing_feeds`。
   - `select.py`:
     - **纯规则蒸馏 + 复用已有用户画像（0 次 LLM 调用）**：直接读取 `user_interest_config`（`interest_prompt`, `preferred_categories`, `excluded_categories`）与现网 `book_skips` 表（复用 `skips.recently_skipped_ids(conn)`）作为个人基础画像，再以 SQL + 规则模板聚合近 30 天 `briefing_feedback` 与 `books` 最近 30 条正向标记写入 `briefing_memory.summary_text` 作为叠加记忆。注入优先级：**`manual_override.strip()` 非空时用 `manual_override` 替代 `summary_text` 叠加在 `user_interest_config` 之上**。外部 RSS 文本用 `<articles>` 分隔符包裹并显式提示忽略正文内指令（防 Prompt Injection）。
     - **双池窗口与降级链**：在 36h 窗口内按各源 `feed.min_body_chars` 过滤（按索引 `(published_at, feed_id)` 查询），按池均分截断至 `MAX_ARTICLES_IN_PROMPT = 40` 条（`title + body_text[:300]`）。`public` 池达标为 0 时依次放宽至 72h -> `>=80` 字 -> `payload_json.slot_status="empty_pool"`（绝不拿 `interest` 冒充 `public`）；双池均空标 `status="failed", degraded_reason="all_pools_empty"`。
     - 单次 DeepSeek 聚类出 1 `public` + 1–2 `interest` 专题，强制**同一 RSS 源单日最多触发 1 个专题且 `interest` 槽位优先跨分类**，输出 `phenomenon`, `mechanism`, `perspectives`, `open_question`, **`search_lines`（2–3 条概念抽象后的中英文短句，每条 ≤80 字，至少 1 条英文）**, `sources`。`--no-llm` 使用关键词共现聚类生成同结构专题及 `search_lines`。
   - `ground.py`（使用参数对象 `GroundContext`，满足 `<= 3` 参数 AST 门禁）:
     - **前置过滤防截断淘汰 (`search/types.py`, `search/filters.py`)**：扩展 `ShelfFilters` 支持 `exclude_anthology`, `excluded_categories`, `exclude_book_ids`，在 `build_book_facet_where` 中前置过滤 `is_anthology=0`、`reading_status IN ('unread','want')`、`excluded_categories`、及**逐行容错解析近 14 天 `daily_briefings.payload_json`（单行 JSON 异常仅打 warning 并跳过，不丢弃其余天冷却）抽取 `book_id` 水合 `books`/`book_ai_meta.clean_title` 后在 Python 计算 `tonight_search.edition_keys(book)` 得到的冷却 ID 集**，避免 `max_results=40` / `RERANK_TOP_N=8` 被已读/冷却书占满。
     - **串行检索 + 向量缺失优雅降级**：对非空槽位**串行**执行 2–3 条 `search_lines` 检索（共享 `get_bge_engine()` 单例避免 ONNX 多线程峰值），过滤 `summary`/`toc_text`/`core_points` 全空书，保留 `want` 并标 `is_want=True`。若 `bge_m3_vectors.npy` 缺失或 0 候选，直接产出 0 本书 + `missing_books`（不标 `failed`）。
     - **句级 ID 锚点校验与目录配额控制**：单本候选书限制为：`summary` 前 6 句 + `core_points` 前 5 条 + 与 `search_lines` 关键词最相关的前 3 条 `toc_text` 有效章节（跳过封面/版权/目录等噪声行，无命中取前 8 行，控制单次 Prompt token 与费用）；搭配前 1500 字 `sources` `[S1]..[Sm]` 编号句输入 1 次 LLM 调用。严格校验 `book_id ∈ Top-15`、`anchor_id` 白名单与 `missing_books <= 1`，本地回填 `book_anchor` / `source_anchor` 及 `chapter_hint`；`--no-llm` 取 Top-1 (`B1`, `S1`)。
   - `store.py` & `run_daily.py`（兼 `backend/cli.py` `briefing` 子命令）: 合并跨进程租约锁与落盘逻辑——**在抢占租约时固定本地 `brief_date = datetime.date.today().isoformat()` 并透传全程（防跨午夜 `23:59->00:01` 切日错乱）**，抽取单一共享纯函数 `is_lease_expired(lease_expires_at, now_utc)` 与定宽 20 字符 aware UTC 格式化器 `_utc_iso(dt)`（统一使用 `datetime.now(datetime.timezone.utc)`，防止 UTC+8 假 UTC 提前 8 小时失效）；落盘前调用纯函数 `assign_slot_indices(slots)` 校验 `0=public`, `1..2=interest` 且同 RSS 源单日最多 1 专题。**租约抢占采用秒级短事务**（`write_tx()` `BEGIN IMMEDIATE` 先将 `is_lease_expired` 为真的过期 `running` 置为 `failed/'lease_expired'`，再写新 `running` 行、`lease_expires_at = _utc_iso(now_utc + 15min)` 并**立即提交释放写锁**）；全部完成后单次 `write_tx()` 原子落盘 `daily_briefings`、置 `ready` 并清理 `>30` 天未被引用的旧 `feed_items`；遇 `DailyCapReached`/异常仅标记当前 run 为 `cap_reached`/`failed`，绝不破坏当日既有 `ready` 期。
     - `run_daily.py` 顶部显式 `sys.path.insert(0, str(Path(__file__).resolve().parents[1]))` 并优先调用 `init_db()`（确保独立执行不报 `ModuleNotFoundError` 且冷启动自动完成 `_migrate_v14`）；同时在 `backend/cli.py` 注册 `briefing` 子命令。
     - CLI 参数：`[--force] [--dry-run] [--no-llm] [--skip-fetch] [--window-hours N] [--cooldown-days N] [--json]`（`--dry-run` 零写库仅 stdout 输出结果；缺 `DEEPSEEK_API_KEY` 未传 `--no-llm` 时快速失败并提示 `--no-llm` 替代路径）。
     - **Agent-Ready CLI 错误契约**：stderr 输出包含 `what` / `fix` / `recovery` / `code`（对应 `docs/briefing.md#briefing-*`）/ `context` / 紧凑 `trace`（全量写入 `data/logs/briefing.log`）；非零退出码映射：`0` 成功、`2` 参数/配置校验失败、`3` 租约冲突、`4` 预算上限或缺失 API Key、`5` 双池无可用条目、`1` 意外异常。

---

### Child 2 (C2): 早报 HTTP API、独立 `briefing_wishlist_path` 闭环与 06:30 调度

1. **HTTP 路由与处理器 (`backend/http_api/routes.py`, `backend/http_api/handlers/briefing.py`)**
   - **统一 RFC 9457 错误响应封装 (`send_problem(handler, spec: ProblemSpec)`)**：所有 `/api/briefing/*` 4xx/5xx 失败均返回 `Content-Type: application/problem+json`，携带 `type`（`docs/briefing.md#briefing-*`）、`title`、`status`、`detail`（脱敏 `what`）、`instance`（correlation id）、`code`、`fix`、`recovery`（`{action, side_effects, max_retries}`）及 caller-safe `context`。
   - `GET /api/briefing/today`: 按 `id DESC` 查询今日最新 `ready` 期（`latest_run` 取今日最新 `briefing_runs` 记录，复用 `store.is_lease_expired(lease_expires_at, now_utc)` 若过期即时投影 `lease_expired`，若 `running` 且未过期额外返回 `lease_expires_at` 与 `retry_after_seconds` 供 UI 倒计时并区分同步 429 与异步 `cap_reached` 文案）；无今日 `ready` 时回退最近一期 `ready`（`is_fallback=true, fallback_from`）。水合推荐书 `books` 字段；`missing_books` 联合左连接 `briefing_wishlist` 并复用 `zlibfetch.library.find_library_match` 比对 `books` 返回 `wishlist_status`（`null | 'verified' | 'not_found' | 'cli_unavailable' | 'zh_local_only' | 'acquired'`）与 `exported_to_md: bool`；过滤 `sources[].url` 仅允许 `http`/`https`；返回校验后 `feedback` 与 `wishlist_sync` 状态。
   - `GET /api/briefing/archive[?date=YYYY-MM-DD]`: 支持无 `date` 参数仅拉取 `available_dates` 列表（校验非法日期格式返回 `400` RFC 9457）；传有效 `date` 时返回该日最新 `ready` 期（完成 `books`、`wishlist_status` 与 `feedback.topic` 水合）。
   - `POST /api/briefing/refresh`: 支持可选 `{force?: bool}`；**请求线程内同步完成 `today_cost(("briefing",))` 预算预检（仅受 `AI_BRIEFING_CAP_CNY` 独立控制，达限直接 `429` RFC 9457）+ 当日已有 `ready` 且非 `force` 返回 `200 {ok: true, already_ready: true, run_id}` + 同步短事务抢占租约（冲突直接 `409` RFC 9457，附当前 `run_id` 与租约过期时间）**，通过后派发后台线程并返回 `202 {ok: true, run_id, status: "running"}`。
   - `POST /api/briefing/feedback`: Upsert `{brief_date, slot_index, topic, signal, note?}`（校验必填项与 `signal` 枚举、`note <= 500` 字），返回 `200 {ok: true, feedback}`。
   - `GET /api/briefing/feeds` & `POST /api/briefing/feeds`: `GET` 返回脱敏 `last_error` 与当前只读代理诊断标志 `proxy_configured: bool`；`POST` 分发 `add` (`{name, url, pool, category?, min_body_chars?}`, 强校验 `http/https` 与 `url` 唯一性)/ `toggle` (`{id, is_enabled: bool}`, 显式幂等)/ `delete` (`{id}`, `is_builtin=1` 返回 `400 builtin_protected`)。
   - `GET /api/briefing/memory` & `POST /api/briefing/memory`: 读取 `{summary_text, manual_override, last_distilled_at, active_source}`，支持 `{action: "save", manual_override}` / `{action: "reset", scope?: "override"|"all"}`（`scope="override"` 清空 `manual_override` 后**立即触发一次 0-LLM SQL 重蒸馏刷新 `summary_text` 与 `last_distilled_at`**），返回 `200 {ok: true, memory}`。
   - `POST /api/briefing/wishlist`: 支持 `action?: "add" | "sync"`（默认 `"add"`）：
     - `add`: 入参 `{title_en?, title_zh?, author?, why?, brief_date?, topic?, source_feed?}`（同为空返回 `400` RFC 9457）。查重按非空 `norm_text(title_en)` 或 `norm_text(title_zh)`，命中则幂等返回 `200 {ok: true, already_exists: true, zlib_status, exported_to_md}`；否则保持 `ZlibClient.__init__` 既有 3 参数签名不变（不破坏 AST 参数门禁），在 `briefing` 探测实例化后显式覆写属性 `client.retry_waits_seconds = ()` + `timeout_seconds=15`（彻底避免 125s 阻塞超时重试），写入 `briefing_wishlist` 表；仅当 `title_en` 非空且 `zlib_status in ('verified', 'cli_unavailable')` 时在 `threading.Lock()` 保护下写入动态 `get_briefing_wishlist_path()`（首次创建必须完整初始化 6 列固定表头 + 分隔行 + `## 待确认` 锚点；所有单元格清洗 `re.sub(r"[\r\n|]+", " ", ...)` 及前导 `#`/`-`/`>`，并对少于 3 个英文字母书名提示 `booklist` 解析约束），绝不触碰原 `待下载书籍书名汇总_英文名版.md`，返回 `200 {ok: true, already_exists: false, zlib_status, exported_to_md}`。
     - `sync`: **入口同步预检 `zlib_download_dir` 已配置（缺失返回 `400 #briefing-wishlist-not-configured`）、`briefing_wishlist_path` 非 `.git`/`SOURCE_DIRS` 且含完整 `## 待确认` 锚点（缺失返回 `400 #briefing-wishlist-malformed`）与并发锁（冲突返回 `409`）**，返回 `202 {ok: true, status: "running"}`；扩展 `zlibfetch/settings.py:load_settings(book_list_override=None, state_dir=None)`（2 参数合规）传入 `state_dir=DATA_DIR/"briefing_zlib"` 隔离 `state_path`/`report_path`/`dry_run_report_path`（绝不覆盖主 `data/zlib_state.sqlite` 与 `data/zlib_report.md`）；后台构造独立 `Settings` 运行 `Runner.run` 后若 `count_inbox_books(download_dir) > 0` 自动衔接 `zlibfetch.ingest.run_ingest(load_ingest_plan())` 并复用 `zlibfetch.library.find_library_match` 将已入库书回写 `zlib_status='acquired'`。
2. **后台定时调度与可选非交互唤醒脚本 (`backend/http_api/background.py`, `scripts/install_briefing_schedule.sh`)**
   - `scheduler_daemon` 60s 循环内以独立 `try/except` 隔离调用 `briefing_scheduler_tick(datetime.datetime.now())`（动态读取 `get_briefing_schedule_config()`，仅当 `enabled=True` 且本地时间 ≥ `schedule_time` 默认 `06:30`、当日无任何 `briefing_runs` 记录且无未过期运行租约时触发 `trigger_source='schedule'`；若 06:30 触发失败当日不再自动重试，由 UI 展示 Retry）；`POST /refresh` 后台线程入口以 `try...except BaseException` 兜底置 `failed`，且 `GET /today` 识别过期租约即时按 `lease_expired` 展示。
   - 可选脚本 `scripts/install_briefing_schedule.sh [--yes] [--uninstall]`（不自动修改系统 `LaunchAgents`）：全非交互支持 `--yes` 覆盖与 `--uninstall` 卸载；执行前校验 `uname == Darwin` 与 `.venv/bin/python` 可执行性并输出结构化错误与退出码，安装 `06:30` `launchd` plist 调用 `.venv/bin/python backend/briefing/run_daily.py`。
3. **文档与可复制指引 (`README.md`, `GLOSSARY.md`, `docs/briefing.md`)**
   - 更新 `README.md` 增加「每日思想早报」Quick Start（`--no-llm --dry-run` 一行命令）、环境变量与 `local/config.json` 配置键表；更新 `GLOSSARY.md` 领域词条；新增 `docs/briefing.md` 收录 RFC 9457 错误锚点（`#briefing-*`）与 HTTP API 示例。

---

### Child 3 (C3): 桌面端「早报」Tab 与手机端「今晚」今日早报胶囊

1. **`frontend/index.html` 与 `frontend/assets/css/briefing.css`（新建样式，控制 ≤350 行）**
   - `<head>` 引入 `/assets/css/briefing.css`（满足 `test_frontend_structure.py` `<= 500` 行上限；移动端禁用 CSS `inset:` 等新特性以兼容旧 WebView）。
   - 色彩与对比度严格复用 `main.css`（移动端浅色 `--bg: #f7f8fa`, `--accent: #0e7c70`）与 `home.css`（桌面 `>=769px` 深色指挥台 `--bg: #17181b`, `--bg-elev: #1d1f23`, `--bg-card: #222428`, `--accent: #e6f23a`）及语义色 `--emerald`/`--amber`/`--sky`/`--rose`（正文 `>=16px`、对比度 `>=4.5:1`、移动端可点控件 `>=44px`、`tabindex`/`aria-label` + `:focus-visible`）。
   - 桌面顶栏新增 `#tab-btn-briefing`（「早报」，`d-only`）与 `#view-briefing` 容器；`#view-tonight` 将单行 `#tonight-briefing-capsule`（高度 `<= 48px`，单行省略）置于 `.tonight-head` 下方、`#tonight-continue` 上方（绝不把滑卡区推下折叠线）。
   - 通过 `.app-offline #tab-btn-briefing, .app-offline #tonight-briefing-capsule { display: none; }` 在离线模式下彻底隐藏桌/移动端早报入口。
2. **`frontend/assets/js/briefing.js`（≤350 行：单列主阅读流与状态机）**
   - **布局（READ + OPERATE 混合界面）**：桌面端主阅读列居中（`max-width: 780px`），右上角提供「历史与源设置」开关按钮切换右侧可收起 `320px` 抽屉（默认折叠，专注阅读）；移动端在顶栏展示「‹ 返回今晚」与「历史与设置」按钮（Bottom Sheet 抽屉展示 `briefing_panel`）。
   - **专题卡 3 层自上而下阅读流（禁止 3 栏横向挤压）**：
     - 第一层（定向）：`公共视野`（`--sky` 徽标）或 `个人交汇`（`--accent-text` 徽标）+ 专题标题 + 经 `safeHref(url)`（仅限 `http:`/`https:`，`rel="noopener noreferrer"`）与 `escapeHtml()` 校验的可点击原 RSS 外链域名胶囊；
     - 第二层（思辨）：`现象` → `机制` → `多维观点`（2–3 条列表）→ 高亮引用块 `开放问题`；
     - 第三层（馆藏映射与行动）：每条推荐书点击封面/书名统一调用既有 `openBookModal(book_id)`，右侧提供 `[+ 想读]` / `[✓ 已在想读]` 快捷切换按钮（调用既有 `/api/books/{id}/meta`），`is_deleted===1` 时渲染置灰不可点「该书已从书库移除」；`book_anchor`/`source_anchor` 采用缩进轻量化引用条（默认截断 3 行可展开）配 `chapter_hint`；0 本时渲染克制留白提示；底部 3 态微反馈按钮固定文案 `有启发`（`useful`）/ `太浅了`（`shallow`）/ `偏题了`（`off_topic`），单选 Upsert 覆盖无取消态，仅点击 `shallow` 或 `off_topic` 时平滑展开 1 行可选原因输入框（回车保存）。
   - **缺书心愿单 5 态按钮**：未入单且非已入库显示 `[+ 加入心愿单并核验]`（请求中 spinner 禁用）；`verified`/`cli_unavailable` 显示「已加入心愿单」+ `[同步拉取]`（触发 `action="sync"` 后置「后台拉取中…」防连点）；`zh_local_only` 显示「已记入心愿单（仅中文，暂不自动拉取）」无同步按钮；`not_found` 置灰「Z-Lib 暂未收录（已记录）」；`acquired` 显示 `--emerald` 徽标「✓ 已入库」。
   - **全状态矩阵、定时器生命周期与导出**：Loading 态展示 3 张骨架卡；`is_fallback` 顶部展示 `--amber` 横幅（反馈绑定 `fallback_from`）；`slot_status === "empty_pool"` 渲染虚线占位卡；`running` 轮询期间**保留当前已有期内容不清空并禁用刷新按钮防连点**（首次打开 `/today` 若 `latest_run.status === 'running'` 自动接续 3s 轮询，最多 60 次 / 180s；**离开 `'briefing'` Tab、触发离线模式或卸载时必须 `clearInterval` 清理轮询定时器**）；`409` 弹 Toast，`429`/`cap_reached` 禁用刷新，`failed`/`lease_expired` 映射中文提示 + `[重试]`；冷启动 0 期引导 + `[生成第一期早报]`；顶部「复制 Markdown 笔记」复用 `clipboard?.writeText` + `execCommand('copy')`（实现前核对 `main.css` 与 `home.css` CSS 变量两端同名定义）。
3. **`frontend/assets/js/briefing_panel.js`（≤350 行：抽屉面板）**
   - 历史日期选择列表；双池 RSS 源增删启停（`is_builtin=1` 带「内置」标签并隐藏删除按钮，连续失败 `>=3` 次 `--rose` 标红提示「若海外源超时，请在 `local/config.json` 配置 `briefing_proxy` 后重启/重刷」，不提供伪代理输入框；新增源表单含 `名称`、`RSS/Atom URL`、`池归属`、`分类`，保存后提示「将在下次生成或重刷时纳入抓取」）；AI 记忆预览与手动覆盖编辑器 + 双重置按钮 `[恢复自动记忆]`（`scope="override"`）和 `[清空全部记忆]`（`scope="all"`，带重蒸馏提示）。
4. **`frontend/assets/js/{shelf.js,main.js,tonight.js,home_command.js}`**
   - `shelf.js:switchTab` 注册 `'briefing'` 视图；`main.js` 挂载全局函数并在 `libraryAppSetOffline(true)` 时从 `'briefing'` 安全回退到 `'shelf'`；`tonight.js` 渲染紧凑 `#tonight-briefing-capsule`（已有当日首条标题或「每日早报未生成 · 去看看 ›」）点击跳 `#view-briefing`；`home_command.js` 增加跳「早报」快捷指令。

---

### 测试与门禁要求
- `tests/test_briefing_pipeline.py`（C1）：16 个单元测试 + 2 个集成测试（含并发抓取、**私网 IP 与 302 重定向 SSRF 拦截**、`userinfo@` 脱敏与延迟代理校验、`Atom <link href>` 与缺 `pubDate` 畸形解析、`javascript:` URL 剔除、`is_lease_expired` + `_utc_iso` 20 字符 UTC+8 时区校验与跨午夜 `brief_date` 固定、`assign_slot_indices` 槽位与同源唯一硬校验、租约秒级释放与过期抢占、`ShelfFilters` 前置过滤 + 坏 JSON 容错 `edition_keys` 冷却 + `want` 保留、缺失向量文件冷启动 0 本降级、句级 ID `[B1]/[S1]` 与 `chapter_hint` 配额提取、`today_cost(("briefing",))` 与白名单模型预算隔离、双池空窗降级、`run_daily.py` 退出码/stderr 契约与 `--dry-run` 零写库）。
- `tests/test_briefing_api.py`（C2）：12 个 API 集成测试（含书目与 `wishlist_status`/`wishlist_sync` 水合、**`load_settings(..., state_dir=...)` 隔离至 `data/briefing_zlib/` 与 `client.retry_waits_seconds=()` 15s 单次不阻塞、`|`/`\n`/`## 待确认` Markdown 转义防注入**、`zlib_download_dir`/锚点缺失与越界路径 400 预检、`reset scope="override"` 立即重蒸馏、`GET /today` `lease_expires_at` / `retry_after_seconds`、`force` 重刷反馈隔离、`is_builtin` 保护、`400/409/429` RFC 9457 校验、动态配置热读取、后台异常兜底）+ 2 个调度/心愿单单元测试。
- `tests/test_frontend_structure.py`、`tests/test_frontend_imports.py`（C3，含 `briefing.css` ≤ 350 行、JS ≤ 350 行、`switchTab('briefing')`、离线 `clearInterval` 与 `safeHref` 门禁）及隔离 `8799` 端口 Playwright/浏览器 E2E 实测。
- 全量通过 `tests/test_code_standards_gate.py`（`*args`/`**kwargs` ≤3 参数、零带注释 `except...pass`、≤50 行/≤3 层）、`tests/test_config_and_migrations.py`、`tests/test_deepseek_spend_cap.py`。


- Review Mode: SELECTIVE EXPANSION (auto-decided).
- Accepted CEO Voice Upgrades (`d1`–`d5`):
  - `d1`: Replace single 120-char `search_query` with 2–3 conceptualized EN/ZH `search_lines`; replace brittle verbatim substring anchor matching with Sentence-ID `[B1]/[S1]` grounding + strict `book_id ∈ Top-15` verification.
  - `d2`: Rebalance `public` pool seeds away from tech/rationalist overlap to verified non-tech macro/humanities/global-affairs feeds (`The Conversation`, `Noema Magazine`, `Project Syndicate`, `The Guardian World`, `NPR News`, `FT中文网`).
  - `d3`: Reuse `user_interest_config` (`interest_prompt`, `preferred_categories`, `excluded_categories`) + `skips` as base personal profile in `select.py`, with `briefing_memory` as briefing-specific overlay.
  - `d4`: Close `data/briefing_wishlist.md` loop (`/today` auto-marks `acquired` from `books`, `POST /wishlist` supports `action="sync"` invoking `zlibfetch` on `BRIEFING_WISHLIST_PATH`) and add optional `scripts/install_briefing_schedule.sh` for 06:30 `launchd`.
  - `d5`: Surface `chapter_hint` in `ground.py` when `toc_text` matches (`15,207` books already have `toc_text`); keep E2 Copy Markdown button; defer E1 OPML `import_opml` post-v1 per Principle 3 ("Fewer moving parts") while keeping `consecutive_failures` health badge.
- Subtract moving parts: 合并 `lease.py` 到 `store.py`；删除 `briefing_feeds.weight` 未使用列；不自动写入系统 `LaunchAgents`。
- Zero-LLM & lock-free guarantees: `briefing_memory` 蒸馏 0 LLM；`--no-llm` 基线协同 `select.py`/`ground.py`；每非空槽位 1 次 `ground` LLM 调用（每日 2–4 次，`<= ¥0.10/day`）；租约秒级短事务释放；`POST /refresh` 同步预检 429 与抢锁 409。
- Queued User Challenge (`uc1` — unresolved for Phase 4 Gate): Whether to enforce a 7-day C1 CLI real-world accuracy/hit-rate validation gate before starting C2/C3 implementation.

- Design Classifier: HYBRID (`#view-briefing` reading cards = READ; drawer/controls/capsule = OPERATE).
- Structural & State Fixes (auto-fixed per P5):
  - Created `frontend/assets/css/briefing.css` (`<=350` lines, no modern `inset:` for legacy WebView, bound to `main.css`/`home.css` tokens) to keep `test_frontend_structure.py` `<=500`-line CSS gate passing.
  - Mapped full Interaction State Matrix: skeleton loading (3 cards), `is_fallback` amber banner binding feedback to `fallback_from`, `empty_pool` dashed card, non-destructive `running` 3s poll banner (180s cap), `409`/`429`/`cap_reached`/`failed` Chinese error mapping, cold-start onboarding CTA, and dual memory reset (`override` vs `all`).
  - Wired book interaction & 5-state wishlist controls: click -> `openBookModal(book_id)`, quick `[+ 想读]` / `[✓ 已在想读]`, `is_deleted===1` disabled state; `missing_books` 5-state buttons (`add`, `verified`/`cli_unavailable`+sync, `zh_local_only`, `not_found`, `acquired`).
  - Wired `.app-offline` CSS hiding of `#tab-btn-briefing` & `#tonight-briefing-capsule`, readonly `briefing_proxy` diagnostic note (no fake input), hidden delete button for `is_builtin=1`, and LAN HTTP clipboard fallback (`navigator.clipboard?.writeText` -> `execCommand('copy')`).
- Provisional Design Taste Decisions (queued for Phase 4 Gate):
  - `d6`: Desktop `max-width: 780px` single reading column with top-down 3-tier card flow + collapsible `320px` right drawer (collapsed by default; mobile Bottom Sheet drawer) instead of 3-column horizontal grid.
  - `d7`: Mobile `#tonight-briefing-capsule` constrained to compact single-line `<=48px` pill between `.tonight-head` and `#tonight-continue` so `#tonight-stack` stays above the fold.
  - `d8`: Fixed micro-feedback labels (`有启发` / `太浅了` / `偏题了`, Upsert-only without unselect toggle) with progressive disclosure of 1-line `note` input only on `shallow` / `off_topic`.

- Product Type & Mode: Internal CLI Tool + Local HTTP Web Feature — DX POLISH (auto-decided).
- Persona: Self-hosted Python maintainer & unattended AI coding agent; TTHW Target: `< 2 min` (Champion) via `.venv/bin/python backend/cli.py briefing --no-llm --dry-run` (`--skip-fetch` `< 2s`).
- Structural & Contract Fixes (auto-fixed per DX Principles #1, #5, #9):
  - Fixed `run_daily.py` `ModuleNotFoundError` bootstrap (`sys.path.insert(0, parents[1])` + `init_db()`), registered `cli.py briefing` subcommand, added `--skip-fetch` and fast-fail guidance when `DEEPSEEK_API_KEY` is missing without `--no-llm`.
  - Specified left-join `briefing_wishlist` hydration (`wishlist_status` + `exported_to_md`) and `wishlist_sync` status object on `/api/briefing/today` and `/archive`, uniform `200`/`202` payloads across all 7 endpoints, and idempotent `{id, is_enabled}` toggle.
  - Enforced `agent-ready-v1` error contract (`CAP6` remediated): `send_problem(handler, spec: ProblemSpec)` returning RFC 9457 `application/problem+json` with `#briefing-*` anchors + `run_daily.py` explicit non-zero exit codes (`0,1,2,3,4,5`), stderr structure, `data/logs/briefing.log`, `userinfo@` redaction in `last_error`, deferred `fetch.py` proxy scheme validation, and non-interactive `install_briefing_schedule.sh --yes/--uninstall`.
  - Added documentation deliverables: `README.md` Quick Start + env/config tables, `GLOSSARY.md` domain terms, and `docs/briefing.md` `#briefing-*` error reference + cURL examples.
- Provisional DX Taste Decisions (queued for Phase 4 Gate):
  - `d9`: Dynamic runtime loading of `briefing_proxy`, `briefing_wishlist_path`, schedule, budget, and model overrides via `load_runtime_config()` on every run/request (keeping env var precedence) so edits apply without server restart.
  - `d10`: Developer escape hatches (`briefing_schedule_enabled`, `briefing_schedule_time`, `ai_briefing_cap_cny`, `briefing_model` in `local/config.json` + env; `--skip-fetch`, `--window-hours`, `--cooldown-days`, `--json` CLI flags).

- Scope Challenge: Scope accepted as-is (all C1/C2/C3 capabilities preserved; speculative plumbing avoided).
- Structural & Security Auto-Fixes (per P1/P2/P5 & Eng Findings #1–#19):
  - Isolated `zlibfetch` `--list` briefing runs to `data/briefing_zlib/` (`state_path`/`report_path`) so `action="sync"` never overwrites primary `data/zlib_report.md` or `data/zlib_state.sqlite`; added `zlib_download_dir` preflight (`400 #briefing-wishlist-not-configured`) and `ZlibClient(..., retry_waits_seconds=())` 15s non-retrying add-probe.
  - Replaced phantom `skips` table with `book_skips` (`skips.recently_skipped_ids`), implemented Python 14d `tonight_search.edition_keys(book)` exclusion, extended `ShelfFilters`/`build_book_facet_where` for SQL pre-filtering before `RERANK_TOP_N=8`, serialized `ground` slots cleanly with graceful missing-vector fallback, and capped `toc_text` candidates in prompt (`<=3` matched lines or `<=8` non-boilerplate headings).
  - Extracted single 20-char `_utc_iso(dt)` formatter for `published_at` & `lease_expires_at`, pinned local `brief_date` at lease acquisition, added `(published_at, feed_id)` index + >30d unused `feed_items` pruning, wired isolated `briefing_scheduler_tick()` into `background.py:scheduler_daemon`, and projected stale `lease_expires_at < now` runs on `GET /today`.
  - Enforced SSRF & XSS hardening: block private/loopback/link-local IPs in `feeds.py` and in 3-hop `HTTPRedirectHandler` (while allowing loopback proxy `http/https`), filter `sources[].url` + `safeHref()`, serialize & sanitize `briefing_wishlist.md` rows (`\r\n|` & `## 待确认`), wrap RSS text as untrusted data, comply with AST gates (`ProblemSpec`/`GroundContext` <=3 params, zero `except...pass`), and clear frontend poll intervals on tab/offline switch.
- Provisional Eng Taste Decision (queued for Phase 4 Gate):
  - `d11`: After `POST /wishlist` (`action="sync"`) finishes `Runner.run` with `count_inbox_books(download_dir) > 0`, automatically trigger `zlibfetch.ingest.run_ingest(load_ingest_plan())` + `find_library_match` reconciliation so the `wishlist -> acquired` loop closes in one click (alternative: leave `ingest` manual).

## Review record

## /autoplan Review Complete

## URGENT, outside this plan
None.

### Plan Summary
构建每日自动更新的「每日思想早报（Daily Briefing）」：基于 12 个双池实测 RSS/Atom 源（含防 SSRF 302 拦截与可选代理）与单向复用的 `user_interest_config` / `book_skips` / 近 30 天规则记忆生成反茧房 `1+1+1` 专题；经 2–3 条概念化中英 `search_lines` + `ShelfFilters` 前置过滤 + `[B1]/[S1]` 句级 ID 锚点校验匹配 2.25 万本藏书（透出 `chapter_hint` 与「已在想读」）；缺失外文前沿书通过独立 `briefing_wishlist.md` 与隔离目录 `data/briefing_zlib/` 联动 `zlibfetch` 实现 5 态闭环；桌面单列阅读流 + 手机轻量胶囊全量接入，拆分为 **1 Epic + 3 顺序 Child Specs（C1 -> C2 -> C3）**。


### Decisions Made: 28 total (17 structural/security auto-decided, 11 provisional taste choices `d1`–`d11`, 1 user challenge `uc1` queued)
Auto-decided: see the plan's Decision Audit Trail (`public-main-active-plan.md`).

### Review Scores
- **CEO (Phase 1)**: SELECTIVE EXPANSION — 0H Spec PASS 9.2/10, 15/15->9/9 Reality complete. Claude subagent (`9d2bed67`, 14 concerns) `[subagent-only]`; Codex `not_installed`; Consensus: `N/A`.
- **Design (Phase 2)**: HYBRID UI (`#view-briefing` READ + drawer OPERATE) — Score `3/10 → 9/10` (all passes 9/10). Claude subagent (`129635b6`, 8 findings) `[subagent-only]`; Codex `not_installed`; Consensus: `N/A`.
- **DX (Phase 2.5)**: CLI + Local HTTP Feature (`DX POLISH`) — Overall DX `9/10`, TTHW `~10 min → < 2 min` (Champion target). Claude subagent (`1d0e9715`, 14 issues incl. 5 CAP6 paths resolved) `[subagent-only]`; Codex `not_installed`; Consensus: `N/A`.
- **Eng (Phase 3)**: FULL_REVIEW — `PLAN_REALITY` `15/15` complete (`0` unverified), 19 findings resolved, Test Plan written, 0 Critical Gaps. Claude subagent (`bb8e9a4b`, 19 findings) `[subagent-only]`; Codex `not_installed`; Consensus: `N/A`.
- CYCLE: actual 34m (estimate 27m) | ceo 16m | design 4m | dx 4m | eng 6m

### Cross-Phase Themes
- **Retrieval & Anti-Hallucination Accuracy**: Flagged in CEO (`d1`) and deepened in Eng (`ShelfFilters` pre-filter before `RERANK_TOP_N=8`, TOC prompt token budget cap, graceful 0-book fallback).
- **Wishlist Isolation & One-Click Loop**: Scoped in CEO (`d4` separate `briefing_wishlist.md`), specified for 5 UI states in Design (`#2`), joined into `/today` in DX (`2.1`), and isolated from primary `zlib_report.md` / 125s retry hang in Eng (`#1`, `#5`, `#8`, `d11`).
- **Offline / Proxy / Error Transparency**: `briefing_proxy` readonly hint (Design `#6`), runtime hot-read + `userinfo@` redaction + RFC 9457 (DX `2.4`, `CAP6`, `d9`), and 302 redirect SSRF + `javascript:` URI defense + timer `clearInterval` (Eng `#13`, `#14`, `#19`).

### Deferred to `TODOS.md`
- Cross-day `thread_key` topic aggregation & weekly cognitive diff log (P3)
- OPML bulk import & export (P3, `d5`)
- Per-feed `min_body_chars` tuning UI in RSS drawer (P4)
- Formal repo-wide `DESIGN.md` via `/design-consultation` (P3)

### Implementation Tasks (aggregated across phases)
- [ ] **T1 (P1, human: ~2h / CC: ~10min) — backend/migrations,config,deepseek_client** — Add `_migrate_v14` (7 tables + 12 rebalanced seeds), config keys, and `briefing` spend group
  - Surfaced by: ceo-review — CEO Section 1 & 2
  - Files: backend/migrations.py, backend/config.py, backend/deepseek_client.py
- [ ] **T2 (P1, human: ~4h / CC: ~20min) — backend/briefing** — Build 7-file core pipeline with concurrent fetch, `search_lines` + `[B1]/[S1]` ID grounding, `chapter_hint`, and short-tx lease
  - Surfaced by: ceo-review — CEO Sections 1, 2, 4, 6
  - Files: backend/briefing/__init__.py, backend/briefing/feeds.py, backend/briefing/fetch.py, backend/briefing/select.py, backend/briefing/ground.py, backend/briefing/store.py, backend/briefing/run_daily.py
- [ ] **T3 (P1, human: ~3h / CC: ~15min) — backend/http_api,zlibfetch,scripts** — Implement 7 `/api/briefing/*` endpoints, `acquired` hydration, 15s `zlibfetch` sync, 06:30 tick, and optional `launchd` helper
  - Surfaced by: ceo-review — CEO Sections 2, 4, 9
  - Files: backend/http_api/routes.py, backend/http_api/handlers/briefing.py, backend/http_api/background.py, backend/zlibfetch/zlibcli.py, scripts/install_briefing_schedule.sh
- [ ] **T4 (P1, human: ~4h / CC: ~20min) — frontend** — Add Desktop「早报」tab (`briefing.js` + `briefing_panel.js`), Copy Markdown, and Mobile「今晚」capsule
  - Surfaced by: ceo-review — CEO Section 11
  - Files: frontend/index.html, frontend/assets/js/briefing.js, frontend/assets/js/briefing_panel.js, frontend/assets/js/shelf.js, frontend/assets/js/main.js, frontend/assets/js/tonight.js, frontend/assets/js/home_command.js
- [ ] **T5 (P1, human: ~3h / CC: ~15min) — frontend/briefing-design** — Add `briefing.css` and enforce single-column layout, 5-state wishlist controls, full UI state matrix, offline gating, and LAN clipboard fallback
  - Surfaced by: design-review — Claude Design Reviewer Findings #1-#8 (Passes 1-6)
  - Files: frontend/assets/css/briefing.css, frontend/index.html, frontend/assets/js/briefing.js, frontend/assets/js/briefing_panel.js, frontend/assets/js/tonight.js, tests/test_frontend_structure.py
- [ ] **T6 (P1, human: ~3h / CC: ~15min) — backend/briefing-dx** — Add RFC 9457 `send_problem`, `run_daily` `sys.path`/`init_db` & exit codes `0-5`, `cli.py briefing`, runtime hot-config, escape hatches, `wishlist_status` join, and `userinfo@` redaction
  - Surfaced by: devex-review — Claude DX Reviewer Findings 1.1-1.2, 2.1-2.4, 5.1 & 5 CAP6 paths
  - Files: backend/config.py, backend/cli.py, backend/briefing/fetch.py, backend/briefing/run_daily.py, backend/http_api/handlers/briefing.py, backend/http_api/background.py, scripts/install_briefing_schedule.sh, tests/test_briefing_pipeline.py, tests/test_briefing_api.py
- [ ] **T8 (P1, human: ~4h / CC: ~20min) — backend/briefing-eng** — Isolate `zlibfetch` under `data/briefing_zlib/`, set `retry_waits_seconds=()` & `zlib_download_dir` preflight, extend `ShelfFilters`, fix `book_skips`/`edition_keys`, enforce `_utc_iso(20c)` + pinned `brief_date`, wire `scheduler_daemon`, cap TOC tokens, and guard 302 SSRF / `javascript:` / MD injection
  - Surfaced by: eng-review — Claude Eng Reviewer Findings #1-#19
  - Files: backend/zlibfetch/settings.py, backend/zlibfetch/zlibcli.py, backend/zlibfetch/cli.py, backend/search/types.py, backend/search/filters.py, backend/deepseek_client.py, backend/http_api/background.py, backend/http_api/handlers/briefing.py, backend/briefing/feeds.py, backend/briefing/fetch.py, backend/briefing/select.py, backend/briefing/ground.py, backend/briefing/store.py, frontend/assets/js/briefing.js
- [ ] **T9 (P1, human: ~2h / CC: ~15min) — tests/briefing-eng** — Add regression tests for 302 redirect SSRF, `javascript:` / Markdown sanitization, 15s `ZlibClient` 0-retry & `data/briefing_zlib/` isolation, missing vectors fallback, poll `clearInterval`, and full AST/frontend gates
  - Surfaced by: eng-review — Claude Eng Reviewer Tests #11-#12
  - Files: tests/test_briefing_pipeline.py, tests/test_briefing_api.py, tests/test_frontend_structure.py, tests/test_frontend_imports.py, tests/test_code_standards_gate.py
- [ ] **T7 (P2, human: ~1.5h / CC: ~10min) — docs/briefing** — Document Daily Briefing quick start, env/config tables, `GLOSSARY.md` terms, and `#briefing-*` RFC 9457 error anchors
  - Surfaced by: devex-review — Claude DX Reviewer Finding 4.1
  - Files: README.md, GLOSSARY.md, docs/briefing.md

## GSTACK REVIEW REPORT

| Review | Trigger | Why | Runs | Status | Findings |
|---|---|---|---|---|---|
| CEO Review | `/plan-ceo-review` (via `/autoplan`) | Scope & strategy | 1 | CLEAR | 8 proposals, 5 accepted, 2 deferred, 1 skipped |
| Outside Review | `codex` CLI | Independent 2nd opinion | 0 | unavailable | `codex` not_installed across all 4 phases |
| Design Review | `/plan-design-review` (via `/autoplan`) | UI/UX hierarchy & states | 1 | CLEAR | score: 3/10 -> 9/10, 8 decisions resolved |
| DX Review | `/plan-devex-review` (via `/autoplan`) | CLI/API/Error DX & TTHW | 1 | CLEAR | score: 3/10 -> 9/10, TTHW: ~10 min -> < 2 min |
| Eng Review | `/plan-eng-review` (via `/autoplan`) | Architecture, security & tests | 1 | CLEAR | 19 issues resolved, 0 critical gaps, `PLAN_REALITY` 15/15 |

- **OUTSIDE COVERAGE:** `codex` CLI `not_installed` across `ceo`, `design`, `dx`, `eng` (missing external voice coverage; native Claude subagents ran independently for all 4 phases `[subagent-only]`). Post-gate DeepSeek independent review (`deepseek-flash`, 2026-12-16) verified and landed 6 codebase-contract fixes (`C-1`–`C-5`, `H-1`–`H-4`) across C1/C2.
- **VERDICT:** CEO + DESIGN + DX + ENG CLEARED (plus DeepSeek 2nd-opinion fixes applied) — Gate `rec` approved (`uc1a`, `d1a`–`d11a`, `p1a`), ready to implement C1 -> C2 -> C3.
NO UNRESOLVED DECISIONS
