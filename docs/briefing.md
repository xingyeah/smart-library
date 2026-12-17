# 每日思想早报（Daily Briefing）技术参考手册

> 相关文档：[使用教程与实操指南](briefing-guide.md) ｜ [架构决策记录 ADR-0006](adr/0006-daily-briefing-dual-pool-and-grounding.md)

每日思想早报（`backend/briefing/`）是一条独立于书架检索的每日专题合成流水线：从双池（`public` / `interest`）RSS 抓取长文，由 DeepSeek 聚类出 1 个去个性化的公共议题与 1–2 个个人交汇议题，再经 BGE-M3 + FTS5 混合检索关联馆藏书籍与逐句出处锚点。

---

## 1. CLI 参考

### 入口命令

```bash
# 经统一 CLI 入口调用
.venv/bin/python backend/cli.py briefing [OPTIONS]

# 或直接运行独立入口（供 launchd / cron 调度）
.venv/bin/python backend/briefing/run_daily.py [OPTIONS]
```

### 参数列表

| 参数 | 类型 / 范围 | 默认值 | 说明 |
|---|---|---|---|
| `--force` | `bool` flag | `False` | 即使当日已存在 `status='ready'` 期次，仍重新合成并覆盖当前展示版本 |
| `--dry-run` | `bool` flag | `False` | 不写 `briefing_runs` / `daily_briefings` / `briefing_memory` 表；配合 `--skip-fetch` 可完全只读 |
| `--no-llm` | `bool` flag | `False` | 跳过 DeepSeek API，改用规则聚类与混合检索得分生成预览，费用恒为 `0.0` |
| `--skip-fetch` | `bool` flag | `False` | 跳过外网 RSS 抓取，直接复用库内既有 `feed_items` |
| `--window-hours` | `int`（`1..720`） | `36` | 候选文章回溯时间窗（小时）；若公共池为空会自动尝试放宽至 `72` 小时与降低正文长度门槛 |
| `--cooldown-days` | `int`（`0..365`） | `14` | 同书及同规范书名不同版本在近期早报的推荐冷却天数 |
| `--json` | `bool` flag | `False` | stdout 输出完整结构化 JSON（而非人类可读摘要） |

### 退出码约定

| 退出码 | 常量 | 触发条件 |
|---|---|---|
| `0` | `EXIT_OK` | 生成成功，或今日已就绪且未传 `--force` |
| `1` | `EXIT_UNEXPECTED` | 未预期异常；完整脱敏堆栈写入 `data/logs/briefing.log` |
| `2` | `EXIT_CONFIG` | 参数越界或运行时配置校验失败（路径、代理、模型、窗口、冷却天数） |
| `3` | `EXIT_LEASE_CONFLICT` | 跨进程存在未过期且处于 `running` 的早报生成任务 |
| `4` | `EXIT_BUDGET_OR_KEY` | 未传 `--no-llm` 时缺失 `DEEPSEEK_API_KEY`，或触发 `ai_briefing_cap_cny` 日预算上限 |
| `5` | `EXIT_EMPTY_POOL` | `public` 与 `interest` 双池均无满足正文长度门槛的新条目 |

失败时 `stderr` 输出一行 JSON（凭证已脱敏）：
```json
{"code":"briefing_invalid_window","what":"...","fix":"...","recovery":"...","context":{},"trace":"..."}
```

### 定时调度安装脚本（macOS）

```bash
bash scripts/install_briefing_schedule.sh [--yes] [--uninstall]
```

- `--yes` / `-y`：覆盖已存在的 `~/Library/LaunchAgents/com.smartlibrary.dailybriefing.plist`（每日 `06:30` 运行 `backend/briefing/run_daily.py`，日志写 `data/logs/briefing-launchd.log`）。
- `--uninstall`：卸载并移除上述 LaunchAgent plist。非 macOS（`uname -s != Darwin`）直接退出码 `2`。

---

## 2. 运行时配置键

同时支持环境变量与 `local/config.json`（无需重启 HTTP 服务，支持热读取；环境变量优先）：

| 环境变量 | `local/config.json` 键 | 类型 / 约束 | 默认值 | 说明 |
|---|---|---|---|---|
| `LIBRARY_BRIEFING_PROXY` | `briefing_proxy` | `http://` / `https://` URL，不含控制字符 | `""` | 抓取外网 RSS 时的 HTTP 代理（允许本机 `127.0.0.1` 代理端）；留空直连 |
| `LIBRARY_BRIEFING_WISHLIST_PATH` | `briefing_wishlist_path` | 须位于 `BASE_DIR` 内，禁止 `.git`、`local`、`books/inbox` 等敏感路径及符号链接逃逸 | `data/briefing_wishlist.md` | 独立 6 列早报心愿单文件路径 |
| `LIBRARY_BRIEFING_SCHEDULE_ENABLED` | `briefing_schedule_enabled` | 布尔值（环境变量 `0/false/no/off` 为关闭） | `true` | 服务内后台每日单次自动触发开关 |
| `LIBRARY_BRIEFING_SCHEDULE_TIME` | `briefing_schedule_time` | `HH:MM`（`00..23:00..59`） | `"06:30"` | 服务内自动触发本地时间 |
| `AI_BRIEFING_CAP_CNY` | `ai_briefing_cap_cny` | 有限非负浮点数（拒绝 `null`/`bool`/`NaN`/`inf`） | `1.0` | 早报独立日费用上限（CNY），与搜索 `AI_DAILY_CAP_CNY` 完全隔离 |
| `LIBRARY_BRIEFING_MODEL` | `briefing_model` | 白名单：`deepseek-flash`、`deepseek-v4-pro`、`claude-haiku-5-5` 或当前 `DEEPSEEK_MODEL` | `deepseek-flash` | 早报合成与书目精排所用模型 |

---

## 3. 内置双池 12 路信源

数据库初始化（v14 迁移）默认写入 6 个公共视野（`public`）与 6 个个人交汇（`interest`）内置源（`is_builtin=1`，禁止删除但可停用）：

| 池 (`pool`) | 名称 | 分类 | `min_body_chars` |
|---|---|---|---|
| `public` | The Conversation | 学术公共 | 200 |
| `public` | Noema Magazine | 思想前沿 | 200 |
| `public` | Project Syndicate | 宏观经济 | 150 |
| `public` | The Guardian World | 国际评论 | 200 |
| `public` | NPR News | 公共新闻 | 150 |
| `public` | FT中文网 | 财经商业 | 80 |
| `interest` | MIT Technology Review | 科技前沿 | 200 |
| `interest` | 少数派 | 效率科技 | 100 |
| `interest` | 阮一峰博客 | 技术随笔 | 200 |
| `interest` | Quanta Magazine | 基础科学 | 200 |
| `interest` | Astral Codex Ten | 认知社科 | 200 |
| `interest` | Farnam Street | 思维决策 | 200 |

---

## 4. 数据库 Schema（v14 新增 7 表）

定义位于 [backend/migrations.py](../backend/migrations.py)：

- **`briefing_feeds`**：RSS/Atom 订阅配置与失败计数（`pool IN ('public','interest')`，`UNIQUE(url)`，`consecutive_failures`、`last_fetched_at`、`last_error`）。
- **`feed_items`**：去重抓取正文（`UNIQUE(feed_id, guid)`，建有 `(published_at, feed_id)` 与 `(fetched_at)` 索引，保留近 30 天）。
- **`briefing_runs`**：跨进程执行租约与费用账本（`trigger_source IN ('schedule','cli','manual')`，`status IN ('running','ready','failed','cap_reached')`，索引 `(brief_date, status, id DESC)`）。
- **`daily_briefings`**：每日槽位持久化载荷（`slot_type IN ('public','interest')`，`UNIQUE(run_id, slot_index)`，内含序列化 `payload_json`）。
- **`briefing_feedback`**：用户专题反馈（`UNIQUE(brief_date, slot_index)`，`signal IN ('useful','shallow','off_topic')`，`note <= 500` 字）。
- **`briefing_memory`**：单行长记忆（`id = 1`）：存近 30 天 0-LLM 蒸馏摘要 `summary_text` 与人工覆盖指令 `manual_override`。
- **`briefing_wishlist`**：早报独立缺书心愿单记录（`zlib_status IN ('verified','not_found','cli_unavailable','zh_local_only','acquired')`、`exported_to_md`）。

---

## 5. HTTP API 契约

### `GET /api/briefing/today`
- **响应 `200`**：
  ```json
  {
    "today": "2026-12-17",
    "brief_date": "2026-12-17",
    "is_fallback": false,
    "fallback_from": null,
    "spent_cny": 0.1236,
    "cap_cny": 1.0,
    "latest_run": {"id": 2, "status": "ready", "lease_expires_at": "...", "retry_after_seconds": 0},
    "slots": [{"slot_index": 0, "slot_type": "public", "topic": "...", "payload": {"books": [], "missing_books": [], "sources": []}}],
    "feedback": {"0": {"signal": "shallow", "note": "..."}},
    "wishlist_sync": {"running": false, "last_result": null, "last_error": ""}
  }
  ```
- 若今日尚未就绪但存在往期 `ready` 期次，返回往期数据并置 `is_fallback: true`、`fallback_from`。

### `GET /api/briefing/archive`
- 无 `date` 参数：返回 `200 { "available_dates": ["2026-12-17", ...] }`（最近 `ready` 期次列表）。
- 带 `?date=YYYY-MM-DD`：校验格式合法性后返回该期次全量槽位与反馈；格式非法返回 `400 #briefing-invalid-date`。

### `POST /api/briefing/refresh`
- **请求体**：`{ "force": false | true }`
- **行为**：同步校验 `DEEPSEEK_API_KEY`、预算余额（超限 `429`）与运行中租约（冲突 `409`）。若今日已有 `ready` 且 `force=false` 返回 `200 { "ok": true, "already_ready": true, ... }`；否则获取新租约后启动后台线程，返回 `202 { "ok": true, "already_ready": false, "run_id": 3, "status": "running" }`。

### `POST /api/briefing/feedback`
- **请求体**：`{ "brief_date": "YYYY-MM-DD", "slot_index": 0, "topic": "...", "signal": "useful"|"shallow"|"off_topic", "note": "..." }`
- **约束**：`slot_index` 必须为非负整数（拒绝 `bool`），`note` 长度 `<= 500` 字符。按 `(brief_date, slot_index)` 幂等 upsert。

### `GET / POST /api/briefing/feeds`
- `GET`：返回所有订阅源列表（`url` 与 `last_error` 内嵌凭证均经脱敏）及顶层 `"proxy_configured": bool`。
- `POST` 按 `action` 分派：
  - `"add"`：`name`（`1..80` 字）、公网 `http/https` `url`（实时 DNS/SSRF 预检，拒绝内网/回环/CGNAT/保留地址并在落库前掩码 userinfo）、`pool`（`public`/`interest`）、`category`（`<= 40` 字）、`min_body_chars`（钳制在 `60..2000`）。
  - `"toggle"`：正整数非布尔 `id` + `is_enabled`。
  - `"delete"`：正整数非布尔 `id`；内置源（`is_builtin=1`）拒绝删除并返回 `400 #builtin-protected`。

### `GET / POST /api/briefing/memory`
- `GET`：返回 `summary_text`、`manual_override` 与当前生效模式 `active_source`（`manual` / `auto`）。
- `POST`：`action="save"` 写入人工覆盖 `manual_override`；`action="reset"` 需传 `scope="override"|"all"`（`override` 保留并立即按近 30 天反馈与书库交互重蒸馏，`all` 清空全部记忆字段）。

### `POST /api/briefing/wishlist`
- `action="add"`：需至少传入 `title_en` 或 `title_zh`（截断至 200 字），对 Z-Library 发起 15 秒零重试实时探测（仅 `verified` / `cli_unavailable` 且含 `title_en` 时写 6 列安全 Markdown 行入 `briefing_wishlist.md`）。
- `action="sync"`：预检 `zlib_download_dir` 与心愿单 `## 待确认` 锚点后，后台使用隔离目录 `data/briefing_zlib/` 触发 `zlibfetch` 下载与自动入库（`202`）。

---

## 6. RFC 9457 错误锚点索引

- `#briefing-invalid-config` (`400`)：配置校验失败（路径/代理/模型/预算）
- `#briefing-api-key-missing` (`400`)：未配置 `DEEPSEEK_API_KEY`
- `#briefing-cap-reached` (`429`)：超过 `ai_briefing_cap_cny`
- `#briefing-lease-conflict` (`409`)：已有运行中的租约任务
- `#briefing-invalid-date` (`400`)：归档日期非 `YYYY-MM-DD`
- `#briefing-invalid-feedback` (`400`)：反馈字段缺失、布尔类型越界或 `note > 500` 字
- `#builtin-protected` (`400`)：尝试删除 `is_builtin=1` 的内置源
- `#briefing-invalid-feed` (`400`)：RSS/Atom 源参数、ID 或域名解析校验失败
- `#briefing-invalid-feed-action` (`400`)：不支持的 RSS 操作 `action`
- `#briefing-feed-not-found` (`404`)：指定 RSS 源不存在
- `#briefing-duplicate-feed` (`400`)：RSS/Atom URL 已存在
- `#briefing-invalid-memory-action` (`400`)：不支持的记忆操作 `action`
- `#briefing-invalid-memory-scope` (`400`)：记忆重置 `scope` 非 `override` / `all`
- `#briefing-invalid-wishlist` (`400`)：心愿单添加请求缺少书名
- `#briefing-invalid-wishlist-action` (`400`)：不支持的心愿单操作 `action`
- `#briefing-wishlist-not-configured` (`400`)：未设置 `zlib_download_dir`
- `#briefing-wishlist-malformed` (`400`)：心愿单文件缺失或缺少 `## 待确认` 段落标题
- `#briefing-sync-conflict` (`409`)：心愿单后台下载任务已在运行

---

## 7. 前端模块边界与门禁约束

| 文件 | 职责 | 行数门禁 |
|---|---|---|
| [briefing.js](../frontend/assets/js/briefing.js) | 状态机、3s 串行 `setTimeout` 轮询、`seq` 竞态防抖、反馈草稿缓存与写请求派发 | `<= 350` |
| [briefing_view.js](../frontend/assets/js/briefing_view.js) | 纯 HTML/Markdown 渲染、`safeHref`（拦截非 `http/https`、`//` 及 userinfo）与工作台壳挂载 | `<= 350` |
| [briefing_panel.js](../frontend/assets/js/briefing_panel.js) | 右侧抽屉 / 移动底抽屉管理面板（历史日期白名单、源管理、AI 长期记忆） | `<= 350` |
| [briefing.css](../frontend/assets/css/briefing.css) | 桌面三栏 + `@container` + 移动 `375px` 响应式与 `prefers-reduced-motion`（禁止 `inset:`） | `<= 350` |
