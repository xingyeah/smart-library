# 命令行参考

书库的命令行工具都在 `backend/` 和 `scripts/` 下，用仓库里的虚拟环境运行，从仓库根目录执行：

```bash
.venv/bin/python backend/cli.py --help
```

不要用系统自带的 `python3`：它可能加载另一套架构的 numpy，导入时直接失败。

标了「花钱」的命令会调用 DeepSeek，费用记在 `ai_usage` 表，「整理」页能看到今日用量。离线工具只记账、不受每日上限限制。

## 启动与安装

| 命令 | 作用 |
|---|---|
| `./install.sh` | 交互式安装，可重复运行，已完成的步骤会跳过。见 [入门教程](tutorial-getting-started.md) |
| `./start.sh [端口]` | 编译原生库（已是最新时跳过），加载 `local/.env`，然后在 `0.0.0.0:<端口>` 启动服务，端口默认 8765。服务在 `caffeinate -s` 下运行，接着电源时 Mac 不会睡眠 |
| `scripts/build_native.sh` | 单独编译 `backend/native/` 下的原生加速库 |
| `scripts/verify.sh` | 发版前的完整检查：Python 测试、前端检查、iOS 类型检查 |
| `scripts/install_service.sh [--uninstall]` | 装成登录后自动启动、崩溃后自动重启的服务（LaunchAgent `com.smartlibrary.server`），日志在 `data/server.log`。重启：`launchctl kickstart -k gui/$(id -u)/com.smartlibrary.server` |
| `scripts/update.sh` | 拉取最新代码；`requirements.txt` 变了就重装依赖；装了自动启动时重启服务。有未提交的改动时拒绝更新 |
| `scripts/install_briefing_schedule.sh` | 早报的可选开机唤醒，见 [早报参考](briefing.md) |

## `backend/cli.py`

```text
cli.py organize [--limit N] [--ocr] [--workers N]
cli.py search "<搜索词>"
cli.py recommend "<一句话描述>"
cli.py interests
cli.py briefing [...]
```

| 子命令 | 作用 |
|---|---|
| `organize` | 扫描配置的所有来源目录，解析、去重、归档进 `Library/`、更新索引。`--limit` 每个来源最多扫几个文件（默认全部），`--ocr` 对扫描版 PDF 用 Apple Vision 识别文字，`--workers` 并发解析线程数（默认 8）。结束时打印一段 JSON 结果 |
| `search` | 书架搜索，打印前 10 本和耗时 |
| `recommend` | 「按描述推荐」：打印前 10 本、匹配度和推荐理由 |
| `interests` | 按你的兴趣设置和标记过的书推荐 10 本 |
| `briefing` | 每日思想早报流水线，参数见 [早报参考](briefing.md) |

## 导入流水线

导入新书的完整顺序见 [如何导入新书](howto-import-books.md)。

### `backend/stage1_organize.py`（花钱）

把一个收件箱目录里的电子书分类、改名并移进分类子目录，同时写进分类索引表。

```text
stage1_organize.py <inbox_dir> [--dest DIR] [--source-name NAME] [--batch-size 15] [--workers 16]
                               [--dry-run] [--skip-xlsx] [--run-stage2]
```

| 参数 | 默认 | 作用 |
|---|---|---|
| `inbox_dir` | 必填 | 要整理的目录 |
| `--dest` | 同 `inbox_dir` | 归档根目录。文件移到 `<dest>/<分类代码>_<分类>/<书名>.<扩展名>`，重名时文件名后加哈希前缀 |
| `--source-name` | `微信读书` | 写进索引表的来源名 |
| `--batch-size` | 15 | 每次 DeepSeek 请求分类几本 |
| `--workers` | 16 | 并发请求数 |
| `--dry-run` | 关 | 只预览分类，不移动文件、不写索引 |
| `--skip-xlsx` | 关 | 只写 CSV，跳过较慢的 XLSX |
| `--run-stage2` | 关 | 完成后接着跑 `update_pipeline.py` |

索引表是仓库根目录的 `电子书分类索引与简介目录.csv` 和 `.xlsx`。写入先写临时文件再原子替换，中途失败不会留下半个文件。

### `backend/update_pipeline.py`（默认花钱）

第二阶段：把来源目录里的新文件入库，并做简介优化、AI 书目整理、经典度计算、向量编码。

```text
update_pipeline.py [--sync-vectors] [--full-optimize] [--no-ai]
```

| 参数 | 作用 |
|---|---|
| `--sync-vectors` | 等 BGE-M3 向量编码完成再退出。不加时编码转到后台，日志在 `data/bge_sync.log` |
| `--full-optimize` | 对全库重做简介与目录优化，而不只是新书 |
| `--no-ai` | 跳过新书的 DeepSeek 书目整理 |

### `backend/repair_titles.py`（`translate` 花钱）

修复机器生成的「中文 (English)」书名。分四步，`apply` 之前不改 `books` 表：

| 子命令 | 作用 |
|---|---|
| `plan` | 找回每本「中文 (English)」书的英文原名，存进 `title_repair` 暂存表 |
| `translate [--limit N] [--workers 8]` | DeepSeek 翻译暂存的书名，校验不过的只保留英文名 |
| `sample [--n 30]` | 随机抽几本打印改前和改后 |
| `apply` | 先备份数据库，再写入书名和派生的搜索字段，重新编码向量 |

### `backend/sync_display_titles.py`

让卡片上显示的书名（`book_ai_meta.clean_title`）和书的正式书名重新一致。`preview [--n 20]` 只看，`apply` 写入。

### `backend/rewrite_template_summaries.py`（`--run` 花钱）

找出导入时带来的坏简介，让 DeepSeek 读正文重写简介、分类和标签。坏简介指三种：空的；版权页、英文介绍等不是中文简介的原文；大段用词和很多书相同的套话（“紧扣日常生活与心智成长实践……”）。不带参数只统计，不改任何东西。

| 参数 | 作用 |
|---|---|
| `--run` | 真的重写，每本约 0.007 元 |
| `--max-cny N` | 历次运行合计花到 N 元就停，默认 40 |
| `--limit N` | 这次最多处理 N 本 |

第一次运行前自动备份数据库。按 Ctrl-C 可以中断，再运行同一条命令接着做。手写的简介和书名不会改。读不到正文的书（扫描版 PDF、DjVu）和 DeepSeek 内容审查拦下的书保持原样。

### `backend/enrich_ai.py`（`run` 花钱）

为书生成干净书名、关键词、难度和类型标签，存进 `book_ai_meta`，不改原字段。

```text
enrich_ai.py run [--limit N] [--ids ID ...] [--category 分类] [--force] [--workers 16] [--no-reindex]
enrich_ai.py report
```

`--force` 重做已有结果的书，`--no-reindex` 完成后不重建向量缓存。`report` 列出 AI 判的分类和书库分类不一致的书。

### `backend/build_bge_index.py`

增量同步 BGE-M3 向量索引：只编码内容变了的书。`--force` 全部重编，`--sync-status` 完成后把所有书的 `index_status` 标成 `SYNCED`。

### `backend/backfill_file_metadata.py`

为旧文件补 `book_files` 的内嵌书名、内嵌作者和 ISBN（这三列是后加的）。`--limit N` 限制数量。

## 维护与修复

| 命令 | 作用 |
|---|---|
| `backend/preview_book_splits.py` | 只读：列出「一条记录里混了几本不同的书」的候选，报告写到 `data/split_preview.md` |
| `backend/split_undo.py` | 撤销某次拆分的函数库。网页「整理」页的回滚按钮对拆分记录会调用它 |

| `backend/relocate_paths.py plan\|apply --map OLD=NEW ...` | 书换了盘或换了电脑后，改写数据库里所有存了文件路径的字段。`plan` 只读预览每条规则命中多少行；`apply` 先备份数据库再改写。规则按旧前缀从长到短匹配，每条路径只改一次 |
| `backend/relocate_paths.py orphans` | 只读，搬迁前在旧电脑上跑：列出 `Library/` 里来源文件已经不在、只剩这一份的文件（相对 `Library/` 的路径，一行一个），给 `rsync --files-from` 用 |
| `backend/relocate_paths.py relink` | 按数据库在 `Library/` 下重建缺失的硬链接 |
| `backend/relocate_paths.py verify` | 只读：统计指向不存在文件的路径，列出前 20 条；有缺失时退出码为 1 |

搬迁的完整步骤见 [如何把书库装到另一台 Mac 上](howto-install-on-new-mac.md)。拆分和回滚本身在网页上做，见 [日常维护](howto-maintenance.md)。

## 评估工具

改搜索或推荐的排序前后各跑一次，见 [如何改动和验证代码](howto-develop.md)。

| 命令 | 作用 |
|---|---|
| `backend/eval_search.py [--mode shelf\|describe\|both] [--only ID] [--save F] [--compare F] [-v] [--ai] [--local] [--holdout]` | 用 `tests/search_eval/queries.json` 的标注查询评估搜索。`--ai` 加上 DeepSeek 精排（花钱，有缓存），`--local` 给书架搜索加上本地精排（不花钱，要几分钟） |
| `backend/eval_recommend.py [--save F] [--compare F]` | 评估兴趣推荐：藏起一部分标记过的书，看能排到第几 |
| `backend/eval_build.py generate\|label\|review\|verify` | 用 DeepSeek 扩充评估查询集，写到 `tests/search_eval/generated_queries.json`（花钱）。`label --hand` 改为给 `queries.json` 里手写的查询逐本标注 |

## 相关

- [配置参考](reference-config.md)
- [HTTP 接口参考](reference-http-api.md)
- [如何导入新书](howto-import-books.md)
