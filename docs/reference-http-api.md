# HTTP 接口参考

网页、iPhone app 和 Android app 用的是同一套接口。服务默认监听 `0.0.0.0:8765`，路由表在 `backend/http_api/routes.py`，处理函数在 `backend/http_api/handlers/`。

## 通用规则

### 访问口令

| 请求来源 | 规则 |
|---|---|
| 本机（`127.0.0.1`、`::1`，且 `Host` 是 `localhost`、`127.0.0.1` 或 `[::1]`） | 不需要口令 |
| `GET /api/ping` | 任何来源都不需要口令，只回答「这是书库服务」 |
| 其他所有请求 | 需要口令 |

口令是 `data/lan_token` 里的一串随机字符，第一次启动时生成，文件权限只有你本人可读。带口令有两种方式：

- **Cookie**：`lib_token=<口令>`。两个手机 app 每个请求都这样带。
- **地址参数**：`?token=<口令>`。服务回 302，设上 `lib_token` Cookie（`HttpOnly`、`SameSite=Lax`、一年有效），并跳转到去掉 `token` 的同一地址，口令不会留在浏览器地址栏里。

口令不对或没带时返回 403。本机检查同时看 `Host` 头，防止别的网站通过 DNS 重绑定冒充本机。

### 请求和响应

- `POST` 请求的 `Content-Type` 必须是 `application/json`，否则 415。这样普通网页表单无法跨站提交。
- 请求体最大 2 MB，超过返回 413；不是合法 JSON 返回 400。
- 响应一般是 `application/json; charset=utf-8`，出错时形如 `{"error": "<原因>"}`。早报接口的错误用 RFC 9457 格式，见 [早报参考](briefing.md)。
- 未知的 `/api/...` 路径返回 404 JSON；处理过程中出未预期的异常返回 500，详情只写进服务日志。
- 每个连接空闲 60 秒后断开。

下面的 `<id>` 是书的编号（`books.id`）。

## 连接

| 方法与路径 | 作用 |
|---|---|
| `GET /api/ping` | `{"ok": true, "app": "smart-library"}`。手机 app 用它在几个地址里找到哪个能连上，再把口令发过去 |
| `GET /api/connection` | `{"ok": true, "addresses": [...]}`：这台服务可用的地址，局域网地址在前；装了 Tailscale 且已连接时也有 Tailscale 地址 |

## 书架与书

| 方法与路径 | 作用 |
|---|---|
| `GET /api/stats` | 全库统计：总数和按分类、格式等的计数 |
| `GET /api/books` | 书架：搜索、筛选、排序、分页，参数见下表 |
| `GET /api/books/<id>` | 一本书的详情：元数据、所有文件副本、外部评分和书评 |
| `GET /api/books/<id>/similar` | 语义相近的书。和详情分开取，详情可以先显示 |
| `POST /api/books/<id>/meta` | 修改书名、作者、分类、简介、标签，以及标记：`reading_status`（`unread`、`want`、`reading`、`read`）、`is_favorite`、`user_rating`（0 到 5，截到范围内）。只改请求体里出现的字段 |
| `POST /api/books/batch_meta` | 一次给多本书设标记：`{"items": [{"id": 1, "reading_status": "read", "is_favorite": true}]}` |
| `POST /api/books/<id>/progress` | 保存阅读进度，字段：`progress`、`chapter_idx`、`offset`、`pdf_page`、`label`、`opened_at`，以及 `text`（屏幕上最前面的一小段原文，换个排版也能找回这个位置） |
| `POST /api/reading/sync` | 和 KOReader 互换阅读进度，一次最多 200 本：`{"books": [{"id": 1, "size": 文件字节数, "read_at": 毫秒, "place": …, "is_finished": true, "marked_at": 毫秒}]}`。`place` 是 `{"page", "pages"}`（PDF）或 `{"source", "text", "offset"}`（EPUB，`source` 是章节文件名），读过之后才带；`is_finished` 改过之后才带。返回每本书的 `progress`、`read_at`、`is_finished`，别处读得更新时还有 `place`；书库里没有这个编号或文件大小不符时返回 `is_unknown` |
| `POST /api/books/<id>/enrich_refresh` | 让 DeepSeek 按书的目录和正文重新生成分类和简介（花钱） |
| `POST /api/books/<id>/delete` | 软删除：书从书架、搜索和推荐里消失，文件搬到 `removed_books_dir`。`confirmed_file_ids` 用来确认哪些文件可以搬走 |

### `GET /api/books` 的参数

| 参数 | 默认 | 取值 |
|---|---|---|
| `q` | 空 | 搜索词，最多取前 200 个字。为空时按筛选和排序浏览 |
| `page` | 1 | 从 1 开始 |
| `page_size` | 24 | 1 到 200 |
| `sort_by` | `relevance` | `relevance`、`classic`（经典度）、`quality`、`title`、`pub_desc`、`pub_asc`、`imported`（最近导入）、`imported_asc`、`opened`（最近打开）、`rating`（我的评分）、`ext_rating`（外部评分） |
| `category` | 空 | 分类名，多个用逗号分开 |
| `language` | 空 | `zh-CN`、`zh-TW`、`en`，可多个 |
| `format` | 空 | `epub`、`pdf`、`azw3`、`mobi`，可多个 |
| `source_dir` | 空 | 来源名，即配置里 `source_dirs[].name` |
| `reading_status` | 空 | `want`（想读）、`reading`（在读）、`read`（已读），可多个 |
| `only_favorite` | 关 | `1` 或 `true` 只看收藏 |
| `has_rating` | 关 | `1` 或 `true` 只看有外部评分或书评的书 |
| `pub_period` | 空 | `thisyear`、`lastyear`、`2020s`、`2010s`、`2000s`、`1990s`、`1900s`（20 世纪）、`pre1900`、`ancient`（1990 年以前），可多个，之间是「或」 |
| `author` | 空 | 只看这位作者的书 |

同一类筛选里的多个值之间是「或」，不同类之间是「且」。值为空或 `全部` 时不筛选。

## 阅读

| 方法与路径 | 作用 |
|---|---|
| `GET /api/books/<id>/read[?chapter=N]` | EPUB、MOBI、AZW3、TXT 转成的网页内容和目录 |
| `GET /api/books/<id>/epub_asset?path=<书内路径>` | EPUB 里的图片和样式表 |
| `GET /api/books/<id>/mobi_image?idx=N` | MOBI、AZW3 里的第 N 张图 |
| `GET /api/books/<id>/stream` | 原文件，支持 `Range` 分段请求（PDF 阅读器用） |
| `GET /api/books/<id>/download` | 原文件，作为附件下载 |
| `GET /api/books/<id>/pdf_layout` | PDF 页数、每页尺寸（点）和缓存版本 |
| `GET /api/books/<id>/pdf_page/<n>` | 第 n 页渲染成的 JPEG（从 1 开始），手机阅读用，宽 1242px；`?w=1860` 取墨水屏模式用的宽图 |
| `GET /api/books/<id>/pdf_text/<n>` | 第 n 页的文字块：`{"ok", "blocks": [{"text", "role", "top"}], "paragraphs"}`，双语对照用 |
| `POST /api/translate` | 翻译一句话：`text`、`source_lang`、`target_lang`、`engine`（`auto`、`claude`、`deepseek`、`apple`、`google`、`mymemory`）、`book_id` |
| `POST /api/translate/batch` | 翻译多段：`paragraphs` 数组，其余同上 |

## 搜索与推荐

| 方法与路径 | 作用 |
|---|---|
| `POST /api/recommend/describe` | 按一句话描述推荐：`description`、`top_k`、`language`、`ai`（是否加 DeepSeek 精排） |
| `POST /api/search/ai_rerank` | DeepSeek 给搜索结果的前几本打分重排：`query`、`ids`（花钱，有缓存） |
| `POST /api/search/local_rerank` | 用本地精排模型给搜索结果的前 20 本重排：`query`、`ids`（不花钱，要几秒）。没有重排时 `ok` 为 `false`，`reason` 是 `notneeded`（短查询）、`nomodel` 或 `busy` |
| `GET /api/recommend/interests[?top_k=&language=]` | 按兴趣设置和标记过的书推荐 |
| `POST /api/interests/config` | 保存请求体里出现的设置，并返回新的推荐。字段：`interest_prompt`、`preferred_categories`、`excluded_categories`（分类名数组）、`exploration_ratio`（截到 0 到 0.5）、`schedule_enabled`、`schedule_interval_hours`（至少 1）。类型不对返回 400 |
| `POST /api/recommend/interests/ai` | DeepSeek 按兴趣挑 10 本并写理由（花钱） |
| `GET /api/search_history` | 搜过的句子，最新的在前：`{"items": [{"query", "used_at"}]}` |
| `POST /api/search_history` | `{"query"}`：记一条，重复的移到最前 |
| `POST /api/search_history/delete` | `{"query"}`：删一条 |

## 今晚页

| 方法与路径 | 作用 |
|---|---|
| `GET /api/tonight[?seen=1,2,3]` | `{"continue", "other_reading", "picks"}`：接着读的书、其他在读的书和一批推荐。`seen` 是已经展示过的推荐，下一批不重复 |
| `POST /api/skips` | `{"book_id", "context": "tonight" \| "search", "query"}`：划走一本书。从今晚页划走的书 30 天内不再推荐 |
| `POST /api/skips/undo` | `{"book_id"}`：撤销这本书最近一次划走 |
| `POST /api/tonight/search` | `{"query"}`：AI 找书的下一批：`{"query", "items", "exhausted"}`（花钱，判过的书有缓存） |
| `POST /api/tonight/search/reset` | `{"query"}`：把这句话下划走的书放回来 |
| `POST /api/tonight/search/want` | `{"book_id", "query"}`：从这句话的结果里标为想读 |
| `POST /api/tonight/search/want/undo` | `{"book_id"}`：撤销最近一次这样的标记 |

## 整理

| 方法与路径 | 作用 |
|---|---|
| `GET /api/organize/status` | 整理是否在跑、进度、上一次的结果 |
| `POST /api/organize/start` | 在后台开始整理：`limit_per_dir`、`enable_ocr` |
| `POST /api/organize/rollback` | `{"run_id"}`：回滚一次整理（删掉这次建的 `Library/` 链接，不动来源文件）；对拆分记录则撤销这次拆分 |
| `GET /api/conflicts[?status=pending]` | 待你确认的冲突项，`status` 可以是 `pending` 或其他状态 |
| `POST /api/conflicts/<id>/resolve` | 把一条冲突标为已处理。`action` 为 `update_book` 时同时用请求里的 `title`、`author` 改正候选书并重建它的向量；默认 `resolve` 只标已处理 |
| `GET /api/organize/mismerged` | 找出「一条记录里混了几本不同的书」的候选 |
| `POST /api/organize/split_mismerged` | 拆分：`book_id` 拆一本，或 `batch` 加 `limit` 批量拆 |
| `GET /api/ai/usage` | DeepSeek 今日用量和费用上限 |

## 早报

`/api/briefing/*` 下的 11 个接口见 [早报参考](briefing.md)。

## 静态资源

| 方法与路径 | 作用 |
|---|---|
| `GET /` 或 `/index.html` | 网页本身 |
| `GET /assets/<路径>` | 网页的 JS 和 CSS，带 ETag |
| `GET /vendor/<文件>` | 第三方库（pdf.js 等），带 ETag |
| `GET /covers/<文件>[?w=360\|720]` | 封面图，`w` 返回缩小后的版本 |

## 示例

本机不用口令：

```bash
curl -s 'http://127.0.0.1:8765/api/books?q=认知偏差&page_size=3'
```

```bash
curl -s -X POST http://127.0.0.1:8765/api/search_history \
  -H 'Content-Type: application/json' -d '{"query": "讲认知偏差的入门书"}'
```

从另一台机器访问时带上 Cookie：

```bash
curl -s -b "lib_token=$(cat data/lan_token)" 'http://<局域网地址>:8765/api/stats'
```

## 相关

- [数据模型参考](reference-data-model.md)
- [系统架构](explanation-architecture.md)
- [如何在手机上用](howto-phone-access.md)
