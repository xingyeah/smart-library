# 日常维护

书库平时不需要照看。这一页是出了状况或想查点什么时的操作手册：重启服务、备份与恢复、撤回整理、查外部评分进度、重建向量、看 AI 花费。

下面的命令都在仓库根目录执行。查询数据库的命令用 `sqlite3 -readonly`，只读不写，服务运行中也可以放心跑。

## 如何重启服务

装了自动启动（`scripts/install_service.sh`）的话，一条命令即可：

```bash
launchctl kickstart -k "gui/$(id -u)/com.smartlibrary.server"
```

手动启动的：

1. 找到服务的进程号并让它正常退出：

   ```bash
   kill -TERM "$(lsof -nP -iTCP:8765 -sTCP:LISTEN -t)"
   ```

   服务收到 `TERM` 后会停掉后台线程再退出。

2. 再启动：

   ```bash
   ./start.sh
   ```

   想让它在关掉终端后继续运行，把输出写进日志：

   ```bash
   nohup ./start.sh > data/server.log 2>&1 < /dev/null &
   ```

**验证**：`curl -s http://127.0.0.1:8765/api/ping` 返回 `{"ok": true, "app": "smart-library"}`。

改了后端代码一定要重启，服务不会自动重新加载。只改了前端 JS 或 CSS 时刷新浏览器即可。

## 如何从备份恢复数据库

服务每天自动给数据库做一次一致快照，放在 `backups/library-<日期>-<时间>.db`，保留最新 7 份。`repair_titles.py apply` 等会改大量数据的命令执行前也会先备份。

1. 看有哪些备份：

   ```bash
   ls -lt backups/library-*.db
   ```

2. 停掉服务（见上文）。

3. 把当前的数据库挪到一边，而不是删掉：

   ```bash
   mv data/library.db data/library.db.before-restore
   ```

   ```bash
   rm -f data/library.db-wal data/library.db-shm
   ```

4. 拷回要恢复的那份：

   ```bash
   cp backups/library-<日期>-<时间>.db data/library.db
   ```

5. 启动服务。

**验证**：书架上的书数和你预期的一致；`sqlite3 -readonly data/library.db "PRAGMA integrity_check"` 输出 `ok`。

注意：恢复只回到数据库的那个时刻。之后整理建的 `Library/` 硬链接还在，向量文件也是新的；向量和数据库对不上的书会在下次同步时重新编码，见下文「重建向量」。

## 如何撤回一次整理或拆分

1. 打开网页的「整理」页，找到要撤回的那次记录。
2. 点「回滚」。

整理的回滚会删掉这次建的 `Library/` 硬链接，来源目录里的文件不动。拆分的回滚把文件放回原来的记录。回滚依据的是 `file_ops_log` 里这次的每一步操作，见 [整理与补全原理](explanation-organize-and-enrich.md)。

整理意外中断（比如断电）后，记录可能一直停在「进行中」。确认没有整理在跑后，可以把它标成失败：

```bash
sqlite3 -readonly data/library.db "SELECT id, run_type, status, started_at FROM organize_runs WHERE status = 'running'"
```

上面这条只是查看。确认那几条是旧的中断记录后，在服务停止时把它们改掉：

```bash
sqlite3 data/library.db "UPDATE organize_runs SET status = 'failed' WHERE id IN (<编号>)"
```

## 如何处理「一条记录里混了几本书」

1. 先只读地看候选：

   ```bash
   .venv/bin/python backend/preview_book_splits.py
   ```

   报告写到 `data/split_preview.md`，列出每条候选里的文件以及判断理由。

2. 在网页「整理」页的「合并错了」里拆分单本或批量拆分。
3. 拆错了，用同一页的回滚撤销。

## 如何查看外部评分的补全进度

各渠道、各状态的数量：

```bash
sqlite3 -readonly data/library.db "SELECT source, status, COUNT(*) FROM book_external_meta GROUP BY 1, 2"
```

- `source = 'none'` 的行表示所有渠道都没结果：`not_found` 不再查，`retry` 等 7 天后再查。
- 其他行是某个渠道找到了。

还没轮到的书：

```bash
sqlite3 -readonly data/library.db "SELECT COUNT(*) FROM books b WHERE b.is_deleted = 0 AND NOT EXISTS (SELECT 1 FROM book_external_meta m WHERE m.book_id = b.id)"
```

补全线程每本间隔 4 秒，一天最多处理两万本左右；渠道限流时会暂停 5 到 10 分钟。进度长时间不动时，看服务日志里有没有渠道被拦的提示。

## 如何重建向量

新书入库时向量会自动编码。以下情况需要手动同步：恢复过数据库、手工批量改过书名或简介、向量文件损坏。

只编码内容变了的书：

```bash
.venv/bin/python backend/build_bge_index.py
```

全部重新编码（两万本需要较长时间）：

```bash
.venv/bin/python backend/build_bge_index.py --force
```

完成后重启服务，让它重新加载向量文件。

## 如何查看 AI 的花费

- 网页「整理」页显示今天 DeepSeek 的用量和上限。
- 按天、按功能查明细：

  ```bash
  sqlite3 -readonly data/library.db "SELECT day, feature, calls, ROUND(cost, 2) FROM ai_usage ORDER BY day DESC LIMIT 20"
  ```

- 调整上限：在 `local/.env` 里设 `AI_DAILY_CAP_CNY`（搜索和翻译）、`AI_AUTO_REFRESH_CAP_CNY`（后台简介重写）、`AI_BRIEFING_CAP_CNY`（早报），然后重启服务。见 [配置参考](reference-config.md)。

## 故障排查

| 现象 | 原因和处理 |
|---|---|
| 启动时报 `Address already in use` | 8765 端口已有旧服务在跑。先按「如何重启服务」停掉它 |
| 端口能连上，但所有请求都不回应 | 先别重启。运行 `kill -USR1 $(lsof -tnP -iTCP:8765 -sTCP:LISTEN)`，每个线程停在哪一行会写进 `data/server.log`（用终端启动时直接显示在终端里），服务不会退出。存下这段输出再重启 |
| `database is locked` | 命令行工具和服务同时在大量写入。等命令行工具跑完，或先停服务再跑 |
| 搜索只有关键词结果，语义搜不到 | `data/models/` 下缺模型，服务退回纯关键词搜索。重新运行 `./install.sh` 下载 |
| PDF 页面图片不显示 | 原生库没编译好。运行 `scripts/build_native.sh` 看报错，通常是缺 Xcode 命令行工具 |
| 磁盘空间变小 | `data/pdf_pages/` 是 PDF 页面缓存，超过 2 GB 会自动清理最久没读的书；`data/removed_books/` 是删掉的书，确认不要后可以手动清空 |

## 相关

- [命令行参考](reference-cli.md)
- [数据模型参考](reference-data-model.md)
- [整理与补全原理](explanation-organize-and-enrich.md)
