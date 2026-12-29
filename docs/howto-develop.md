# 如何改动和验证代码

改完代码、合并或推送之前，跑哪些检查、各自查什么，以及改搜索和推荐排序时怎么确认没有变差。

## 前提

- 已经运行过 `./install.sh`，仓库下有 `.venv`。
- 装了 Node（前端检查要用）和 Xcode 命令行工具（iOS 类型检查要用，没有会跳过）。
- 所有命令在仓库根目录执行。

## 步骤

1. 跑完整检查：

   ```bash
   ./scripts/verify.sh
   ```

   它依次做三件事，任何一步失败就停：

   | 步骤 | 内容 |
   |---|---|
   | 1/3 Python 测试 | `tests/` 下全部单元测试，包括代码规范门禁和搜索质量门禁 |
   | 2/3 前端检查 | 每个 JS 模块的语法，以及 TypeScript `checkJs` 类型检查 |
   | 3/3 iOS 类型检查 | 用 `swiftc -typecheck` 检查 iOS app 里不依赖界面的源码 |

   全部通过时最后一行是 `✓ 全部通过`。依赖真实书籍样本的测试在样本缺失时会自动跳过。

2. 只想快速跑一个测试文件时：

   ```bash
   .venv/bin/python -m unittest discover -s tests -p "test_search_units.py"
   ```

   用 `discover -s tests` 而不是 `python -m unittest tests.xxx`：前者会把 `backend/` 加进模块搜索路径，后者会报找不到 `database` 等模块。

3. 改了后端代码，重启服务再到网页上看一眼，见 [日常维护](howto-maintenance.md)。

## 代码规范门禁

`tests/test_code_standards_gate.py` 扫描 `backend/` 下所有 Python 文件，违反就失败：

| 规则 | 上限 |
|---|---|
| 文件行数 | 500 |
| 函数行数 | 50 |
| 嵌套深度 | 3 层 |
| 公开函数的参数个数 | 3 个 |
| 空的 `except: pass` | 不允许，除非带注释说明为什么可以忽略 |

`ios/` 和 `android/` 的源码文件同样不超过 500 行。

`tests/test_no_io_in_write_tx.py` 检查 `write_tx()` 代码块里没有联网、子进程、`sleep` 或搬文件，隔着辅助函数调用也算。

历史上超限的函数列在测试文件的 `ALLOWED_FUNCTION_EXEMPTIONS` 和 `ALLOWED_PARAM_EXEMPTIONS` 里，每条附了理由。**这两个清单只能减少**：新代码不能加进去；某个函数改好后不再超限，测试会要求你把它从清单里删掉。

超限时的常见改法：把一段逻辑提成有名字的辅助函数；多个参数合成一个 dataclass；用提前返回压平嵌套。

## 前端模块的约束

前端没有构建步骤，模块之间的依赖靠测试守住：

- `tests/test_frontend_imports.py`：每个 `import` 的名字在被导入的模块里确实导出了。
- `tests/test_frontend_structure.py`：JS 和 CSS 文件不超过 500 行，阅读器的几个模块之间没有循环导入，也没有需要编译的文件。
- `tests/test_design_rules_gate.py`：每个文件违反设计规则的次数只能减少。改好一处后，把清单里的数字调低。
- `checkJs` 按 ES2020 的标准库检查，旧 WebView 没有的 `replaceAll`、`.at()` 会报错。

手机 app 里的 WebView 可能早于 Chrome 84 且无法升级。设计规则检查只拦 `inset` 简写和 `??=` 这类赋值，其他新特性要自己查兼容性。

`tests/test_docs_links.py` 检查 Markdown 里的相对链接和源码里提到的 `docs/` 路径都存在。

## 改搜索或推荐的排序

排序改动要用离线评估量化，不要只凭几次手工搜索判断。

1. 改之前先跑一次，记下当前分数：

   ```bash
   .venv/bin/python backend/eval_search.py --mode shelf -v --compare tests/search_eval/baseline.json
   ```

   ```bash
   .venv/bin/python backend/eval_recommend.py --compare tests/search_eval/recommend_baseline.json
   ```

2. 改代码。

3. 再跑同样两条命令，对比每条查询和总分的变化。`-v` 会列出每条查询前几名的书，方便看到底哪条变好、哪条变差。

4. 确认是有意的改进后，刷新基线：

   ```bash
   .venv/bin/python backend/eval_search.py --mode shelf --save tests/search_eval/baseline.json
   ```

搜索质量门禁（`tests/test_search_quality.py`）的规则：nDCG@10 比基线低超过 0.02、Hit@3 低超过 0.05、或 Bad@5（前 5 名里不该出现的书）比基线多，任何一条就失败。

两个可选的环境变量：

| 变量 | 作用 |
|---|---|
| `SEARCH_EVAL_DESCRIBE=1` | 门禁里同时评估「按描述推荐」，多花约 50 秒 |
| `SEARCH_EVAL_AI=1` | 门禁里同时评估 AI 精排，每次约 2 元，有缓存 |

**评估读的是你本机的 `data/library.db`。** 书库变了（导入新书、改了书名），分数也会变，这不代表代码变差。基线只在同一份书库数据上可比。

## 故障排查

| 现象 | 原因和处理 |
|---|---|
| `没有 .venv，先运行 ./install.sh` | 按提示运行安装脚本 |
| 门禁报 `Exemptions no longer needed` | 你改好的函数不再超限，把它从豁免清单里删掉 |
| 搜索质量门禁失败，但你没改搜索代码 | 书库数据变了。用 `eval_search.py -v --compare` 看是哪几条查询变了；确认是数据原因后刷新基线 |
| 前端检查报 `缺少 node` | 装 Node |
| numpy 导入失败 | 用了系统 `python3`，改用 `.venv/bin/python` |

## 相关

- [搜索与推荐原理](explanation-search-and-recommend.md)
- [命令行参考](reference-cli.md)：评估工具的全部参数
- [ADR 0002：零构建前端与 checkJs 门禁](adr/0002-zero-build-esm-and-checkjs-gate.md)
