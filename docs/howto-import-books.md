# 如何导入一批新书

把一批新下载的电子书分好类、改好名、入库，并能被搜索和推荐找到。

## 前提

- 已经装好并能启动书库，见 [入门教程](tutorial-getting-started.md)。
- `local/.env` 里配了 `DEEPSEEK_API_KEY`。第一步的分类和改名靠它；没有密钥时，跳过第一步，直接把文件放进来源目录再做第二步。
- 知道要把新书放进哪个来源目录：配置里 `source_dirs` 中的某一个，见 [配置参考](reference-config.md)。

## 先记住一条

**新文件先放进一个不在 `source_dirs` 里的收件箱目录，不要直接丢进来源目录。**

来源目录会被定期整理自动扫描。如果原始文件先被扫进书库，第一步再把它改名、移走，书库里就会留下指向旧路径的记录和一份重复的书。

## 步骤

1. 把新书放进收件箱，比如 `/path/to/inbox`。支持 EPUB、AZW3、PDF、MOBI、AZW、TXT，子目录也会扫。

2. 先试跑一次，不移动文件、不写索引表：

   ```bash
   .venv/bin/python backend/stage1_organize.py /path/to/inbox --dest /path/to/来源目录 --dry-run
   ```

   结束时打印一段 JSON：`discovered` 找到几个文件，`parsed` 解析成功几个。两个数差很多时，先看看收件箱里是不是有损坏的文件。试跑也会调用 DeepSeek 分类，同样花钱。

3. 正式分类、改名、移入来源目录：

   ```bash
   .venv/bin/python backend/stage1_organize.py /path/to/inbox --dest /path/to/来源目录
   ```

   文件被移到 `/path/to/来源目录/<分类代码>_<分类>/<书名>.<扩展名>`，同时写进仓库根目录的分类索引表（CSV 和 XLSX）。重名的文件名后会加一段哈希。

4. 入库并建索引：

   ```bash
   .venv/bin/python backend/update_pipeline.py --sync-vectors
   ```

   依次做：整理入库、优化新书简介、DeepSeek 整理新书的书目信息、算经典度、编码向量。`--sync-vectors` 让它等向量编码完再退出，这样结束后马上就能搜到。不想花钱可以加 `--no-ai`。

5. 修复机器起的「中文 (English)」书名（可选，新书里有英文书时建议做）：

   ```bash
   .venv/bin/python backend/repair_titles.py plan
   ```

   ```bash
   .venv/bin/python backend/repair_titles.py translate
   ```

   ```bash
   .venv/bin/python backend/repair_titles.py sample --n 30
   ```

   看过抽样觉得没问题再写入。`apply` 会先备份数据库：

   ```bash
   .venv/bin/python backend/repair_titles.py apply
   ```

## 验证

- 打开 `http://127.0.0.1:8765`，书架按「最近导入」排序，新书应该在最前面。
- 用一本新书简介里的一句话搜索，它应该出现在结果里。
- 「整理」页的冲突列表里如果有新条目，逐条处理：系统拿不准是不是同一本书时不会自动合并，见 [整理与补全原理](explanation-organize-and-enrich.md)。

外部评分和豆瓣简介不在这个流程里，由后台线程在之后几小时到几天里慢慢补上。

## 故障排查

| 现象 | 原因和处理 |
|---|---|
| 第 2 步报 DeepSeek 错误或费用上限 | 检查 `local/.env` 里的密钥。离线工具不受每日上限限制，但会记账 |
| 新书在书架上出现了两次 | 原始文件被直接放进了来源目录并先被扫进了库。删掉指向旧路径的那条（详情页「删除」），以后先放收件箱 |
| 搜书名能搜到，搜内容搜不到 | 向量还没编码完。没加 `--sync-vectors` 时编码在后台进行，看 `data/bge_sync.log` |
| `Library/` 里没有新书 | `Library/` 和来源目录不在同一个磁盘分区，硬链接建不出来。书仍然在书库里，只是不在 `Library/` 下 |
| `ModuleNotFoundError` 或 numpy 导入失败 | 用了系统 `python3`。改用 `.venv/bin/python` |

## 相关

- [命令行参考](reference-cli.md)：每个命令的全部参数
- [整理与补全原理](explanation-organize-and-enrich.md)
- [日常维护](howto-maintenance.md)：整理出错时怎么回滚
