# 每日思想早报（Daily Briefing）接口与错误手册

## 1. Quick Start CLI

```bash
# 零 LLM 试运行（跳过抓取复用既有 feed_items，零写库）
.venv/bin/python backend/cli.py briefing --no-llm --dry-run --skip-fetch --json

# 独立入口完整执行（抓双池 RSS -> DeepSeek 聚类 -> BGE-M3 + FTS5 匹配藏书）
.venv/bin/python backend/briefing/run_daily.py --force
```

### CLI 退出码约定
- `0`: 成功（或今日已有 `ready` 期且未传 `--force`）
- `1`: 未预期异常（详细堆栈写入 `data/logs/briefing.log`）
- `2`: 参数或配置校验失败（非法 `window-hours`、`briefing_wishlist_path` 越界、`briefing_model` 不在白名单、`briefing_proxy` 非法）
- `3`: 并发租约冲突（当前已有未过期的 `running` 任务）
- `4`: 缺失 `DEEPSEEK_API_KEY`（未传 `--no-llm`）或今日独立预算 `ai_briefing_cap_cny` 已达上限
- `5`: 双池 RSS 均无满足正文长度门槛的新条目

## 2. 运行时配置键（支持环境变量与 `local/config.json` 热更新）

| 环境变量 | `local/config.json` 键 | 默认值 | 说明 |
|---|---|---|---|
| `LIBRARY_BRIEFING_PROXY` | `briefing_proxy` | `""` | 可选 `http://` / `https://` 抓取代理，留空直连 |
| `LIBRARY_BRIEFING_WISHLIST_PATH` | `briefing_wishlist_path` | `data/briefing_wishlist.md` | 独立 6 列早报心愿单路径，严禁越界或指向 `.git`/收件箱 |
| `LIBRARY_BRIEFING_SCHEDULE_ENABLED` | `briefing_schedule_enabled` | `true` | 是否开启服务内每日定时触发 |
| `LIBRARY_BRIEFING_SCHEDULE_TIME` | `briefing_schedule_time` | `"06:30"` | 每日本地触发时刻 `HH:MM` |
| `AI_BRIEFING_CAP_CNY` | `ai_briefing_cap_cny` | `1.0` | 独立日预算上限（与交互搜索额度隔离） |
| `LIBRARY_BRIEFING_MODEL` | `briefing_model` | `deepseek-flash` | 模型白名单：`deepseek-flash` / `deepseek-v4-pro` / `claude-haiku-5-5` |

## 3. HTTP API

- `GET /api/briefing/today`：返回今日最新期（或 `is_fallback=true` 最近一期）、`latest_run`（含 `lease_expires_at` / `retry_after_seconds` / 投影 `lease_expired`）、水合藏书、`slots[].payload.missing_books[].wishlist_status` 与顶层 `wishlist_sync`。
- `GET /api/briefing/archive?date=YYYY-MM-DD`：返回 `available_dates` 列表或指定日期期次详情。
- `POST /api/briefing/refresh`：支持 `{ "force": true }`，同步做预算与租约预检；若今日已就绪且 `force=false` 返回 `200 { already_ready: true }`，否则返回 `202 Accepted` 异步执行。
- `POST /api/briefing/feedback`：提交 `{ "brief_date", "slot_index", "topic", "signal": "useful"|"shallow"|"off_topic", "note" }`。
- `GET / POST /api/briefing/feeds`：查看脱敏后 RSS 状态与 `proxy_configured`；`action` 支持 `add` / `toggle` / `delete`（内置 12 源受保护）。
- `GET / POST /api/briefing/memory`：读取 0-LLM 蒸馏记忆与人工覆盖；`action="reset"`（`scope="override"|"all"`）清空人工覆盖并支持立即重蒸馏。
- `POST /api/briefing/wishlist`：`action="add"` 实时核验 Z-Lib（15s 零重试）并写 `briefing_wishlist.md`；`action="sync"` 在 `data/briefing_zlib/` 隔离拉取并自动回写入库状态。

## 4. RFC 9457 错误锚点索引

- `#briefing-invalid-config` (`400`)：配置校验失败（路径/代理/模型）
- `#briefing-api-key-missing` (`400`)：未配置 `DEEPSEEK_API_KEY`
- `#briefing-cap-reached` (`429`)：超过 `ai_briefing_cap_cny`
- `#briefing-lease-conflict` (`409`)：已有运行中的租约任务
- `#briefing-invalid-date` (`400`)：归档日期非 `YYYY-MM-DD`
- `#briefing-invalid-feedback` (`400`)：反馈字段缺失或超长（`>500` 字）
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
