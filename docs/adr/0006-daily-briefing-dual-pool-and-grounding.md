# 0006：每日思想早报的双池隔离、句级锚点回填与独立心愿单架构

- Status: accepted

## Context

「每日思想早报」要解决私人书库用户的认知盲区问题：既需要结合用户长期阅读偏好与馆藏推荐深度读物，又要避免算法彻底滑入单一兴趣回音室；同时还要避免 LLM 在串联外部新闻与馆藏书籍时捏造书摘、错引章节，以及将外部 RSS 抓取或缺书下载风险扩散到主书库与主下载队列。

## Architecture Flow

```
  12 RSS/Atom 源（6 public + 6 interest）
       │  validate_public_http_url + _PinnedDnsTransport + expat 禁 DTD
       ▼
  feed_items ──▶ select_daily_topics ──(0-LLM 30天反馈+偏好记忆)──▶ 1 public + 1..2 interest 槽位
                     ▲                                                    │
                     │ 仅在各自的 public_by_id / interest_by_id 查找          ▼
                     └────────── ground_books_for_slots ◄── BGE-M3 + FTS5 混合检索
                                     │  LLM 仅返回 book_id + [B1.1] / [S1] 编号
                                     ▼
                            后端严格校对并回填逐字原文
                                     │  (缺失编号直接丢弃，绝不回退错句)
                                     ▼
                    finalize_briefing_run (CAS running->ready)
                       ├── 馆藏书 ──▶ 桌面三栏 / 移动底抽屉卷宗 + 「+ 想读」
                       └── 缺书项 ──▶ 隔离写入 briefing_wishlist.md + data/briefing_zlib/
```

## Decision

1. **双池强制公共席位与池级强隔离**
   将订阅源显式划分为 `public` 与 `interest`，`slot_index=0` 永远归属 `public`；`_hydrate_llm_slots` 分别从 `public_by_id` 与 `interest_by_id` 查源，拒绝公共槽位引用个人兴趣文章。若某池为空，填补诚实的 `empty_pool` 占位卡片并提示原因，而不是拿另一池凑数。

2. **句级 ID 锚点校验与禁止静默回退**
   `ground.py` 把原文片段与候选书摘要/核心观点/目录按 `[S1]`、`[B1.1]` 编号喂给模型，且外源原文包裹在 `<untrusted_source>` 隔离标签内。模型只能返回编号，最终 `book_anchor` / `source_anchor` 由后端字典查表回填；若模型返回不存在的 `book_anchor_id`（幻觉 ID），直接丢弃该引用而不是回退到第一句，避免挂着“馆藏实证”展示错误引文。

3. **SQLite `IMMEDIATE` 跨进程租约 CAS 与 HTTP-Pinning SSRF 防护**
   - `acquire_briefing_lease` 与 `finalize_briefing_run` 共用 15 分钟租约窗口；落盘阶段先执行 `UPDATE briefing_runs SET status='ready' ... WHERE id=? AND status='running'` 并断言 `rowcount == 1`，彻底封堵超时复活的旧 worker 覆盖新期次。
   - 外网直连抓取在解析后立即通过 `_PinnedDnsTransport` 将请求连向已验证公网 IP（封堵 loopback、私网、`100.64.0.0/10` CGNAT、`::ffff:127.0.0.1` 映射及 link-local），仅保留显式 `Host` 头与 `sni_hostname` 完成 TLS 校验，防范 DNS rebinding；XML 解析前先走无 DTD 的 `xml.parsers.expat` 校验，阻断 Python 3.9 C `_elementtree` 下绕过 handler 的 XXE / Billion Laughs 攻击。

4. **独立早报心愿单与 FTS5 候选预筛**
   缺书补全完全隔离在 `briefing_wishlist` 表、`data/briefing_wishlist.md` 与 `data/briefing_zlib/` 状态目录中，绝不读写书库主 `BookDownList.md` 或主 `zlib_state.sqlite`。`GET /today` 水合缺书状态时仅用 `norm_title` + `books_fts` 预筛候选，避免每次刷新页面加载全库 2 万余行记录。Z-Lib 15 秒实时探测置于 `_add_lock` 锁外执行，避免单次超时阻塞后续请求。

5. **0-LLM 记忆蒸馏与四文件无循环前端**
   `briefing_memory` 由近期 `briefing_feedback` 与书库收藏/阅读进度纯本地 SQL + 规则汇总生成，人工覆盖随时优先生效；前端拆分为无环 DAG 四模块（[briefing.js](../../frontend/assets/js/briefing.js)、[briefing_view.js](../../frontend/assets/js/briefing_view.js)、[briefing_panel.js](../../frontend/assets/js/briefing_panel.js)、[briefing.css](../../frontend/assets/css/briefing.css)），全部受限于 350 行门禁与零构建 `checkJs`，且以串行 `setTimeout` + 局部挂载壳保证 3 秒后台轮询不清空设置表单或输入中的反馈草稿。

## Considered Options

- **混池向量重排再过滤多样性**：实现简单，但难以向用户证明某条宏观/社会议题确实未受过往偏好牵引；独立双池更透明可审计。
- **使用第三方库如 `defusedxml` / `feedparser`**：需要向零多余依赖的运行环境引入新包；标准库 `xml.parsers.expat` + `ElementTree` 已在 20 行内完成 DTD 阻断。
- **后台失败自动按分钟重试 LLM**：一旦海外网络波动或预算临界极易连续烧掉额度；每日调度严格遵循“当日至多自动尝试 1 次，失败后由人工重刷恢复”。

## Consequences

- `local/config.json` 配置 `briefing_proxy` 时请求走代理通道而非直连 `_PinnedDnsTransport`，属于显式配置信任边界。
- 前端新增公共 DOM 事件必须同步导出至 `frontend/assets/js/main.js` 的全局 `window` 绑定并保持 4 个早报前端文件各自不超过 350 行（由 `tests/test_briefing_frontend.py` 与 `tests/test_frontend_imports.py` 强制看护）。
- 若日后将早报升级为跨天主线聚合（`TODOS.md` 规划的 `thread_key` 周度演进对比），可直接在 `daily_briefings.thread_key` 既有字段上扩展，无需改动 v14 表结构。
