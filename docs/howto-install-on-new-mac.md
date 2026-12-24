# 如何把书库装到另一台 Mac 上

把书库装到一台新 Mac 上，让它成为正式运行的那台；可以从零开始，也可以把旧电脑上的整个书库（书、标记、阅读进度、评分、向量）搬过去。旧电脑之后可以继续当开发机用。

全新书库只需要做第 1、2、5 部分；搬迁要按顺序做完全部六部分。

## 前提

- 新 Mac：macOS 13 或更新，Intel 或 Apple 芯片都可以；内存 8G 以上，16G 更好。
- 新 Mac 内置盘至少留 15G 给程序和数据（数据库、封面、模型、Python 环境）。书放在外接盘上。
- 一块外接盘，放全部书籍，接在新 Mac 上。下文用 `/path/to/书库盘/<书库目录>` 表示它上面放书的目录。
- 能访问 GitHub、PyPI 和 Hugging Face 的网络。慢的话见文末故障排查里的镜像。

Intel Mac 和 macOS 26 以下的系统没有 Apple 本机翻译，安装时会跳过；其他翻译引擎照常可用。用英文句子搜书时改由 DeepSeek 翻译搜索词；没填 DeepSeek 密钥就只搜英文，不容易找到中文书。

## 第 1 部分：在新 Mac 上装好程序

1. 装 Xcode 命令行工具（同时带来编译器和 Python 3.9）：

   ```bash
   xcode-select --install
   ```

2. 克隆代码到内置盘：

   ```bash
   git clone https://github.com/xingyeah/smart-library.git ~/smart-library
   ```

3. 运行安装脚本：

   ```bash
   cd ~/smart-library && ./install.sh
   ```

   - 第 2 步装 Python 依赖，要下载约 200MB，网络慢时会持续十几分钟，屏幕上有进度。
   - 第 4 步问书目录时：全新书库就输入外接盘上的书目录；**搬迁的话先随便回车用默认值**，第 4 部分会重写配置。
   - 第 5 步问密钥：把 DeepSeek、Anthropic、Google Books 的密钥填进去，会写进 `local/.env`，只有你本人可读。
   - 第 6 步下载模型：搬迁的话选不下载，第 3 部分直接从旧电脑拷，省 1.1G 下载。
   - 第 7 步首次整理：搬迁的话**选否**。

**验证**：`./start.sh`，打开 `http://127.0.0.1:8765` 能看到页面（搬迁的话书架是空的，正常），然后 Ctrl-C 停掉。

## 第 2 部分：把书放到外接盘上

只有搬迁时需要做。旧电脑上的书可能散在好几个盘上，统一拷到外接盘的书库目录下，每个来源一个子目录。

1. 把外接盘接到**旧电脑**上。对每个书目录先试拷，看看要拷什么：

   ```bash
   rsync -a --dry-run --stats "/path/to/旧书目录/" "/path/to/书库盘/<书库目录>/旧书目录/"
   ```

2. 去掉 `--dry-run` 正式拷：

   ```bash
   rsync -a --stats "/path/to/旧书目录/" "/path/to/书库盘/<书库目录>/旧书目录/"
   ```

   不加 `--delete`：目标盘上已有的文件一个都不会删；拷了一半中断了，再运行一次会接着拷。

3. 已删除的书（旧电脑的 `removed_books_dir`，默认 `data/removed_books/`）也拷到 `/path/to/书库盘/<书库目录>/removed_books/`。

4. **`Library/` 只拷「只剩这一份」的文件**。`Library/` 里是来源文件的硬链接（同一份数据的第二个名字），整个拷会变成一份完整副本，多占一倍空间，所以大部分不拷，第 4 部分在新盘上重建。但如果来源文件后来被改名或删掉了，数据就只剩 `Library/` 里这一份，重建不出来，必须拷。在旧电脑的仓库目录里先列出这些文件：

   ```bash
   .venv/bin/python backend/relocate_paths.py orphans > library_only.txt
   ```

   再只拷它们：

   ```bash
   rsync -a --stats --files-from=library_only.txt "/path/to/旧仓库/Library/" "/path/to/书库盘/<书库目录>/Library/"
   ```

**验证**：对比两边的文件数，应该相等：

```bash
find "/path/to/旧书目录" -type f | wc -l
```

```bash
find "/path/to/书库盘/<书库目录>/旧书目录" -type f | wc -l
```

## 第 3 部分：从旧电脑拷数据

从这一步开始，旧电脑上的书库不能再改：停掉之后，那边新加的标记和进度不会带过去。

1. 在旧电脑上停掉服务。用的是自动启动：

   ```bash
   scripts/install_service.sh --uninstall
   ```

   手动启动的：在运行 `./start.sh` 的终端按 Ctrl-C。

2. 在旧电脑上做一份一致的数据库副本：

   ```bash
   sqlite3 data/library.db ".backup '/path/to/中转目录/library.db'"
   ```

3. 把这些拷到新 Mac 的 `~/smart-library/data/`（用外接盘、U 盘或网络共享中转都行）：

   | 文件 | 说明 |
   |---|---|
   | 第 2 步的 `library.db` | 数据库 |
   | `bge_m3_vectors.npy`、`bge_m3_meta.json` | 向量，不拷要全部重新编码，很慢 |
   | `covers/` | 封面 |
   | `models/` | 语义模型，不拷就得重新运行 `./install.sh` 下载 |
   | `lan_token` | 局域网口令。带过去的话手机不用重新输口令 |
   | `split_decisions.json`、`briefing_wishlist.md`（有的话） | 你做过的拆分判断、早报心愿单 |

   不用拷：`pdf_pages/`（缓存，会重新生成）、`*.log`、`removed_books/`（第 2 部分已经拷到外接盘）。

## 第 4 部分：改写路径

数据库里存的是每个文件的绝对路径。书换了位置，这些路径要跟着改。

1. 写新 Mac 的配置 `~/smart-library/local/config.json`，来源目录、`Library` 和已删除书籍都指向外接盘：

   ```json
   {
     "source_dirs": [
       {"path": "/path/to/书库盘/<书库目录>/旧书目录", "name": "旧书目录", "trust_weight": 1.0}
     ],
     "library_dir": "/path/to/书库盘/<书库目录>/Library",
     "removed_books_dir": "/path/to/书库盘/<书库目录>/removed_books"
   }
   ```

   `name` 要和旧电脑配置里的一样，书架的「来源」筛选按它分组。`Library` 必须和书在同一块盘上，硬链接才建得出来。

2. 列出改写规则：旧电脑上每个存书的目录对应外接盘上的哪个目录，旧的 `Library` 和已删除书籍目录也各写一条。先预览：

   ```bash
   .venv/bin/python backend/relocate_paths.py plan \
     --map "/path/to/旧书目录=/path/to/书库盘/<书库目录>/旧书目录" \
     --map "/path/to/旧仓库/Library=/path/to/书库盘/<书库目录>/Library" \
     --map "/path/to/旧仓库/data/removed_books=/path/to/书库盘/<书库目录>/removed_books"
   ```

   每条规则下面列出命中了多少条路径。有规则命中 0 条，多半是旧路径写错了。

3. 把 `plan` 换成 `apply` 再运行一次。它会先把数据库备份到 `backups/`，再一次性改写。

4. 在外接盘上重建 `Library/` 的硬链接：

   ```bash
   .venv/bin/python backend/relocate_paths.py relink
   ```

   输出里的 `source_missing` 是找不到源文件的链接，`failed` 是建不出来的链接（源文件在另一块盘上）。`source_missing` 很多，说明第 2 部分第 4 步漏了：回旧电脑补拷 `orphans` 列出的文件。

   `verify` 不一定是 0：旧电脑上本来就失效的记录（文件早被改名或删掉）搬过来也还是失效。先在旧电脑上跑一次 `verify` 记下这个数，新电脑上的结果和它差不多就对了。

5. 检查还有多少路径指向不存在的文件：

   ```bash
   .venv/bin/python backend/relocate_paths.py verify
   ```

   结果应该和旧电脑上跑出的数差不多（见上一步）。明显更多的话，看它列出的前 20 条：多半是漏了一条改写规则，或者第 2 部分有目录没拷全。补上之后再跑 `plan`、`apply`、`verify`。

## 第 5 部分：让服务常驻并能更新

1. 装成开机登录后自动启动、崩溃后自动重启的服务：

   ```bash
   scripts/install_service.sh
   ```

   日志在 `data/server.log`。以后要重启：

   ```bash
   launchctl kickstart -k "gui/$(id -u)/com.smartlibrary.server"
   ```

2. 以后代码有更新，在新 Mac 上运行：

   ```bash
   scripts/update.sh
   ```

   它拉取最新代码；`requirements.txt` 变了就重装依赖；然后重启服务。

3. 想让 Mac 接着电源时不睡眠：`start.sh` 已经用 `caffeinate -s` 处理了。合盖用电池时仍会睡眠。

**验证**：

- `curl -s http://127.0.0.1:8765/api/ping` 返回 `{"ok": true, "app": "smart-library"}`。
- 书架上的书数和旧电脑一致，随便打开几本能读。
- 「整理」页显示的今日 AI 用量正常，说明密钥读到了。

## 第 6 部分：手机和旧电脑

**手机**：新 Mac 的局域网地址和 Tailscale 地址都和旧电脑不同。在 app 里把服务地址改成新 Mac 启动日志里打印的地址；第 3 部分拷了 `lan_token` 的话，口令不变。浏览器用户重新打开一次带 `?token=` 的地址。见 [如何在手机和平板上用书库](howto-phone-access.md)。

**旧电脑改作开发机**：

1. 在旧电脑的 `local/.env` 里加一行，关掉定时整理、早报定时生成、外部评分补全和简介重写，这些只在新 Mac 上做：

   ```bash
   LIBRARY_BACKGROUND_JOBS=0
   ```

2. 删掉旧口令，让两台机器的口令不同：

   ```bash
   rm data/lan_token
   ```

   下次启动会生成新口令。

3. 开发和跑测试用的是数据库快照。需要较新的数据时，在新 Mac 上做一份副本拷回来（单向，开发机上的改动不回写）：

   ```bash
   sqlite3 ~/smart-library/data/library.db ".backup '/path/to/中转目录/library.db'"
   ```

   拷回来以后，快照里的路径指向新 Mac 的外接盘，开发机上读不了书文件，但搜索、推荐和测试照常。

## 故障排查

| 现象 | 原因和处理 |
|---|---|
| 安装 Python 依赖卡很久 | 网速慢，onnxruntime 一个包就几十 MB。可以换国内镜像：`PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple ./install.sh` |
| 模型下载失败 | `HF_ENDPOINT=https://hf-mirror.com ./install.sh`，或者从旧电脑拷 `data/models/` |
| `relocate_paths.py` 报 `--map needs two absolute paths` | 每条规则必须是 `旧绝对路径=新绝对路径`，含空格的路径整条加引号 |
| `verify` 报很多缺失文件，都在同一个目录 | 那个目录没拷全，或者改写规则写错了。补拷或补规则后重跑 |
| 自动启动后书都打不开，阅读页提示「物理文件不存在或外部磁盘未挂载」，但终端里文件都在 | macOS 不让后台服务读外接盘。到「系统设置 › 隐私与安全性 › 完全磁盘访问权限」点 `+`，按 `Cmd+Shift+G` 输入 `/bin/bash` 添加（服务由 bash 启动，Python 沿用它的权限），再 `launchctl kickstart -k gui/$(id -u)/com.smartlibrary.server`。Python 在选择窗口里是灰的，需要时用 `open -R "$(realpath .venv/bin/python)"` 在访达里找到它，直接拖进列表 |
| 开机后服务一直在重启 | 外接盘比服务晚挂载。服务每 10 秒重试一次，盘挂上后会自动恢复；看 `data/server.log` |
| `update.sh` 报有未提交的改动 | 新 Mac 上不要直接改代码。用 `git status` 看是什么，确认不要后 `git checkout -- <文件>` |

## 相关

- [入门教程](tutorial-getting-started.md)
- [日常维护](howto-maintenance.md)：备份恢复、重建向量
- [配置参考](reference-config.md)
- [命令行参考](reference-cli.md)
