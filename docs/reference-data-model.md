# 数据模型参考

书库的全部状态在一个 SQLite 文件里（默认 `data/library.db`，WAL 模式），加上 `data/` 下的几个缓存文件。这一页列出每张表存什么、关键字段的取值，以及 `data/` 目录里各文件的用途。

表结构由两处建立：`backend/database.py` 的 `init_db()` 建基础表，`backend/migrations.py` 按版本号逐步升级。当前结构版本是 16，记在数据库的 `PRAGMA user_version`。

## 书和文件

### `books`：一条记录一部作品

| 字段 | 含义 |
|---|---|
| `id` | 书的编号，接口里的 `<id>` |
| `dedup_key` | 去重键，由规范化后的书名、作者、卷册、版次组成 |
| `title`、`subtitle`、`author`、`translator`、`publisher`、`pub_year`、`isbn`、`series` | 书目信息。`pub_year` 是文本，以四位年份开头 |
| `norm_title`、`norm_author` | 去掉标点、统一大小写和繁简后的书名、作者，用于去重和排序 |
| `volume_part`、`edition_tag` | 卷册和版次，区分同名的不同卷 |
| `category`、`tags`、`language` | 分类、标签、语言（`zh-CN`、`zh-TW`、`en` 等） |
| `primary_format`、`primary_path`、`archived_path` | 主文件的格式、来源路径、`Library/` 里的硬链接路径 |
| `file_size`、`file_hash`、`page_count`、`source_dir` | 主文件的大小、内容哈希、页数、来源名 |
| `cover_path` | 封面文件名，位于 `covers_dir` |
| `summary`、`summary_source` | 简介及其来源，见下表 |
| `core_points`、`target_audience`、`hyde_queries`、`toc_text` | 核心观点、适合谁读、假想的搜索问句、目录，都进全文索引 |
| `quality_score` | 文件质量分：格式、元数据完整度乘以来源的 `trust_weight` |
| `classic_score` | 经典度，10 到 99.5，见 [整理与补全原理](explanation-organize-and-enrich.md) |
| `douban_rating`、`douban_votes`、`douban_id` | 豆瓣评分（旧字段，新评分在 `book_external_meta`） |
| `reading_status` | `unread`、`want`（想读）、`reading`（在读）、`read`（已读） |
| `is_favorite`、`user_rating`、`user_notes`、`marked_at` | 收藏、我的评分（0 到 5）、笔记、最近一次标记的时间 |
| `read_progress`、`read_pos`、`last_opened_at` | 阅读进度（0 到 1）、位置（JSON）、最近打开时间 |
| `pinyin_search` | 拼音和拼音首字母，供拼音搜索 |
| `index_status` | 向量索引状态：`PENDING` 等待编码，`SYNCED` 已编码 |
| `is_anthology` | 1 表示合集或套装，推荐时排除 |
| `is_deleted` | 1 表示已软删除，书架、搜索、推荐都看不到 |
| `created_at`、`updated_at` | 入库和最近修改时间 |

`summary_source` 的取值：

| 值 | 来源 |
|---|---|
| `xlsx_curated` | 分类索引表里人工整理的简介 |
| `manual` | 你在详情页手工改的 |
| `ai_refreshed` | DeepSeek 按目录和正文重写的 |
| `l2_cleaned` | 清洗过广告和模板话的 |
| `ext_douban`、`ext_google_books`、`ext_open_library` | 外部渠道的简介 |

谁能覆盖谁：

- 外部渠道只在现有简介不到 50 个字、渠道简介至少 60 个字时填进来。
- 后台自动重写不碰 `manual`。
- 分类索引表同步时不覆盖 `manual` 和 `ai_refreshed`。

### `book_files`：一部作品名下的每个文件

| 字段 | 含义 |
|---|---|
| `book_id` | 属于哪本书 |
| `original_path`、`archived_path` | 来源路径、`Library/` 里的链接路径 |
| `format`、`file_size`、`file_hash`、`source_name` | 格式、大小、内容哈希、来源名 |
| `is_primary` | 1 表示主文件 |
| `embedded_title`、`embedded_author`、`isbn` | 文件内嵌的书名、作者、ISBN，用于判断是不是同一部作品 |

### `books_fts`：全文索引

SQLite FTS5 虚表，内容取自 `books`（`content='books'`），索引 13 列：书名、副标题、作者、译者、丛书、分类、标签、简介、核心观点、假想问句、目录、拼音、ISBN。检索时各列权重不同，书名最高。

## 外部信息与 AI 结果

### `book_external_meta`：外部渠道的评分和简介

每本书每个渠道一行（`UNIQUE(book_id, source)`）。

| 字段 | 含义 |
|---|---|
| `source` | `douban`、`google_books`、`open_library`，或 `none`（所有渠道都没结果时的占位） |
| `rating`、`raw_rating`、`votes` | 换算到 10 分制的评分、渠道原始评分、评价人数 |
| `description`、`reviews_json` | 渠道给的简介、书评（JSON 数组） |
| `status` | `success` 拿到了；`not_found` 确认查不到，以后不再查；`retry` 当时有渠道没答复，7 天后再查 |
| `fetched_at` | 查询时间（UTC） |

### 其他

| 表 | 存什么 |
|---|---|
| `book_ai_meta` | DeepSeek 生成的干净书名、关键词、难度、类型、AI 判的分类，`input_hash` 用来判断书变了没有 |
| `online_metadata_cache` | 外部渠道原始响应的缓存 |
| `translation_cache` | 翻译结果缓存，按原文哈希、语言对和引擎 |
| `title_repair` | `repair_titles.py` 的暂存表：旧书名、英文原名、新中文名、状态 |

## 读者的操作

| 表 | 存什么 |
|---|---|
| `user_interest_config` | 只有一行（`id = 1`）：兴趣描述、偏好和排除的分类、探索比例、定期整理的开关和间隔、上次定期整理的时间 |
| `book_skips` | 每次划走一本书：`context` 是 `tonight` 或 `search`，`query` 是当时的搜索句 |
| `search_wants` | 从今晚页 AI 找书结果里标为想读的记录 |
| `search_resets` | 某句话「放回划走的书」的时间点 |
| `search_history` | 搜过的句子，每句一行，`used_at` 是最近一次 |

## AI 调用

| 表 | 存什么 |
|---|---|
| `ai_usage` | 按天、按功能统计 DeepSeek 调用次数、输入输出 token、费用 |
| `ai_rerank_cache` | AI 精排结果缓存 |
| `ai_query_understanding` | 今晚页一句话被 DeepSeek 拆成的搜索方向，每句只拆一次 |
| `ai_query_judgments` | DeepSeek 对「这句话 × 这本书」打的分和理由，判过的不再判 |

## 整理记录

| 表 | 存什么 |
|---|---|
| `organize_runs` | 每次整理或拆分：`run_type`（`cli`、`incremental_cli`、`scheduled`、`manual`、`split`）、`status`、各项计数、开始和结束时间 |
| `file_ops_log` | 每次整理建链接、合并、拆分、删除的每一步文件操作，回滚时按它倒着做 |
| `conflict_inbox` | 等你确认的冲突：`conflict_type` 为 `missing_author`、`ambiguous_duplicate`、`corrupted_title`、`stem_mismatch`；`status` 为 `pending` 或 `resolved` |

## 早报

`briefing_runs`、`daily_briefings`、`briefing_feeds`、`feed_items`、`briefing_feedback`、`briefing_memory`、`briefing_wishlist` 七张表见 [早报参考](briefing.md)。

## `data/` 目录

| 文件 | 用途 |
|---|---|
| `library.db` | 书库数据库 |
| `lan_token` | 局域网访问口令，只有你本人可读 |
| `bge_m3_vectors.npy`、`bge_m3_meta.json` | 每本书的 1024 维向量和对应的书号、内容哈希 |
| `models/bge-m3/`、`models/bge-reranker-v2-m3/` | 本机运行的向量模型和重排模型 |
| `covers/` | 封面图 |
| `pdf_pages/<书号>/` | 手机阅读用的 PDF 页面图片缓存，超过上限时删最久没读的书 |
| `removed_books/` | 软删除的书的文件 |
| `split_decisions.json` | 你对「这个文件是不是这本书」做过的手工判断，拆分时优先用 |
| `split_preview.md` | `preview_book_splits.py` 的报告 |
| `stage1_llm_cache.json` | 第一阶段分类的 DeepSeek 结果缓存 |
| `bge_sync.log` | 后台向量编码的日志 |

数据库每天自动快照一次到 `backups/library-<时间>.db`（数据库所在目录的上一级，默认就是仓库根目录），保留最新 7 份，见 [日常维护](howto-maintenance.md)。

## 相关

- [HTTP 接口参考](reference-http-api.md)
- [系统架构](explanation-architecture.md)
- [ADR 0001：SQLite 写入串行化](adr/0001-sqlite-write-tx-and-no-io-under-conn.md)
