# 配置参考

书库的行为由两处决定：环境变量和一个 JSON 配置文件。两处都可以什么都不写，书库照样能整理、搜索和阅读；只有 AI 相关的功能和外部评分需要密钥。

所有值都在 `backend/config.py`、`backend/deepseek_client.py` 和 `backend/translator.py` 里读取，服务启动时读一次，改完需要重启服务。

## 配置文件的位置

按顺序取第一个存在的：

1. 环境变量 `LIBRARY_CONFIG_PATH` 指向的文件；
2. `local/config.json`；
3. `<数据目录>/config.json`，默认是 `data/config.json`。

`local/` 已在 `.gitignore` 里，不会进本仓库，适合放这台机器自己的路径。文件读不了或不是合法 JSON 时，服务打一条警告并按「没有配置文件」处理。

相对路径一律按项目根目录解析（见下面的 `LIBRARY_BASE_DIR`）。

## 环境变量

| 变量 | 默认 | 作用 |
|---|---|---|
| `LIBRARY_BASE_DIR` | 仓库根目录 | 项目根目录，相对路径从这里算起 |
| `LIBRARY_BACKGROUND_JOBS` | `1` | 设为 `0` 时服务不启动定时整理、早报定时生成、外部评分补全和简介重写，只留每日备份。用在开发机上，让这些事只在正式运行的那台电脑上做 |
| `LIBRARY_DATA_DIR` | `<根目录>/data` | 数据目录：数据库、向量、封面、模型、口令 |
| `LIBRARY_CONFIG_PATH` | 无 | 配置文件的位置，优先于 `local/config.json` |
| `DEEPSEEK_API_KEY` | 无 | 开启 AI 精排、今晚页的 AI 找书、DeepSeek 翻译、书目整理、早报；没有 Apple 本机翻译时，还用来翻译英文搜索词 |
| `DEEPSEEK_MODEL` | `deepseek-flash` | DeepSeek 默认模型 |
| `ANTHROPIC_API_KEY` 或 `ANTHROPIC_AUTH_TOKEN` | 无 | Claude 翻译 |
| `GOOGLE_BOOKS_API_KEY` 或 `GOOGLE_API_KEY` | 无 | Google Books 评分和简介；也可以写在配置文件的 `google_books_api_key` |
| `AI_DAILY_CAP_CNY` | `5` | 搜索和翻译合计的每日费用上限（人民币元），到了就停用 AI 精排和 DeepSeek 翻译，退回普通排序和其他翻译引擎 |
| `AI_AUTO_REFRESH_CAP_CNY` | `2` | 后台自动重写简介的每日费用上限 |
| `AI_BRIEFING_CAP_CNY` | `5` | 每日早报的费用上限，也可以写配置文件的 `ai_briefing_cap_cny` |
| `BOOK_LIST_PASSWORD` | 无 | 拉取 `book_list_url` 时用的 Basic Auth 口令，对方没设口令就不用填 |
| `LIBRARY_BRIEFING_*`、`GMAIL_IMAP_*` | 无 | 早报专用，见 [早报参考](briefing.md) |

`install.sh` 把你输入的密钥写进 `local/.env`（只有你本人可读），`start.sh` 启动时加载它。

## 配置文件的键

| 键 | 类型 | 默认 | 作用 |
|---|---|---|---|
| `source_dirs` | 数组 | 只扫 `books/inbox/` | 要扫描的来源目录，每项的字段见下表 |
| `library_dir` | 路径 | `Library/` | 归档目录：每本书在这里有一个硬链接 |
| `db_path` | 路径 | `data/library.db` | 书库数据库 |
| `covers_dir` | 路径 | `data/covers/` | 封面图 |
| `removed_books_dir` | 路径 | `data/removed_books/` | 删除的书搬到这里，可以找回 |
| `calibre_cfg_dir` | 路径 | `data/calibre_cfg/` | 预留的 Calibre 配置目录，服务启动时创建，当前代码不读写其中内容 |
| `index_csv_paths` | 路径数组 | `[]` | 额外的分类索引 CSV（列：文件名、分类、简介），先于仓库根目录的 `电子书分类索引与简介目录.csv` 读取 |
| `google_books_api_key` | 字符串 | 无 | 同环境变量，环境变量优先 |
| `claude_translate` | 布尔 | `true` | 设为 `false` 时自动翻译不调用 Claude（比如账户没有余额时） |
| `book_list_path` | 路径 | 无 | 早报心愿单要对照的书单 Markdown |
| `book_list_url` | 网址 | 无 | 局域网里另一台电脑发布的书单 Markdown。填了以后，服务每天拉一次（重启后也拉一次，失败隔一小时再试），存到 `data/pulled_book_list.md`，和 `book_list_path` 的书单合并使用。拉不到时保留上一份 |
| `briefing_*`、`ai_briefing_cap_cny` | 多种 | 见早报参考 | 早报的代理、调度时间、模型、费用上限，见 [早报参考](briefing.md) |

目录不存在时服务会自动创建 `library_dir`、`covers_dir`、`removed_books_dir`、`calibre_cfg_dir` 和数据目录。

### `source_dirs` 的每一项

| 字段 | 类型 | 作用 |
|---|---|---|
| `path` | 路径 | 目录位置，递归扫描 |
| `name` | 字符串 | 来源名，显示在书的详情里，也是书架「来源」筛选的值 |
| `trust_weight` | 数字 | 可信度权重，默认 1.0。乘进这个来源每个文件的质量分（`books.quality_score`）。同一本书来了两个同格式的文件时，质量分高的成为主文件；质量分也参与书架排序 |
| `priority` | 整数 | 记录用，当前代码不读取 |

能识别的文件扩展名和格式优先级（同一本书有多种格式时，主文件选分最高的）：

| 扩展名 | 优先级 |
|---|---|
| `.epub` | 100 |
| `.azw3` | 85 |
| `.pdf` | 75 |
| `.mobi` | 65 |
| `.azw` | 60 |
| `.txt` | 30 |

## 示例

```json
{
  "source_dirs": [
    {"path": "/path/to/微信读书导出", "name": "微信读书", "trust_weight": 1.2, "priority": 1},
    {"path": "/path/to/待处理电子书", "name": "待处理电子书", "trust_weight": 1.0, "priority": 2}
  ],
  "library_dir": "Library",
  "claude_translate": false
}
```

## 存在网页里的设置

下面这些不在配置文件里，而是存在数据库的 `user_interest_config` 表，在网页上改：

| 设置 | 在哪里改 | 作用 |
|---|---|---|
| 兴趣描述、偏好分类、排除分类、探索比例 | 「推荐」页的兴趣设置 | 兴趣推荐的输入，见 [搜索与推荐原理](explanation-search-and-recommend.md) |
| 定期整理开关和间隔（小时） | 「整理」页 | 打开后服务每隔这么久自动整理一次来源目录 |

## 相关

- [命令行参考](reference-cli.md)
- [如何导入新书](howto-import-books.md)
- [如何在手机上用](howto-phone-access.md)
