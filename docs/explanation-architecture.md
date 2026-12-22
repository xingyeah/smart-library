# 系统架构：为什么是一个进程、一个文件、一套接口

这个书库给一个人用，跑在一台 Mac 上，管两万多本书。架构的每个选择都围着这个前提：装起来简单、备份就是拷一个文件、出了问题能自己看懂。这一页讲各部分怎么拼在一起，以及为什么这样拼。

## 要解决的问题

一个人的电子书散在好几个地方：微信读书导出的、下载的、多年前存的。同一本书有 EPUB、PDF、MOBI 几个版本，文件名五花八门。想要的是：

- 一个地方看到所有书，同一本书只出现一次；
- 用一句话找书，而不只是靠书名；
- 在电脑和手机上都能读，出门没网也能读；
- 数据都在自己手里。

做成多服务的 Web 应用（数据库服务器、搜索引擎、消息队列）能满足前三条，但对一个人来说，安装和维护成本远超收益，而且第四条也更难保证。

## 整体结构

```text
                      ┌──────────────── 你的 Mac ─────────────────┐
  来源目录  ──整理──▶ │  backend/ （一个 Python 进程，端口 8765）  │
 （各处的书）         │                                            │
                      │   HTTP 线程 ──▶ 路由 ──▶ 处理函数          │
                      │      │                                    │
                      │   后台线程：备份 · 定期整理 · 外部评分 ·   │
                      │             简介重写 · 搜索预热            │
                      │      │                                    │
                      │   data/library.db （SQLite, WAL）         │
                      │   data/bge_m3_vectors.npy （向量）         │
                      │   data/models/ （ONNX 模型）               │
                      │   Library/ （归档的硬链接）                │
                      │   backend/native/ （PDFKit、Vision、翻译） │
                      └───────────────┬────────────────────────────┘
                                      │ 同一套 HTTP 接口
                ┌─────────────────────┼─────────────────────┐
           浏览器 frontend/      iPhone app ios/      Android app android/
                                      │
                            可选的外部服务：豆瓣、Google Books、
                            Open Library、DeepSeek、Claude
```

## 后端：一个进程，标准库 HTTP

`backend/server.py` 启动 Python 标准库的 `ThreadingHTTPServer`，每个连接一个线程。没有 Web 框架：路由是一张正则表（`backend/http_api/routes.py`），处理函数是普通函数，签名都是 `(handler, qs, body, **路径参数)`。

一个请求经过：

```text
请求 ─▶ 口令检查（gate.py） ─▶ POST 时检查 Content-Type 和请求体大小
     ─▶ 路由匹配 ─▶ 处理函数 ─▶ JSON 响应
     出未预期的异常 ─▶ 记日志、回 500
```

同一个进程里还跑着几个后台线程，启动时一起开：

| 线程 | 做什么 | 节奏 |
|---|---|---|
| 备份 | 用 SQLite 备份接口给数据库做一致快照，存到 `backups/`，保留 7 份 | 启动时一次，之后每 24 小时 |
| 调度 | 检查定期整理是否到点；检查早报是否到点 | 每 60 秒 |
| 外部评分补全 | 一本一本问豆瓣、Google Books、Open Library | 每本间隔 4 秒；队列空时每 60 秒看一次 |
| 简介重写 | 给收藏、在读、想读、有评分的书补 DeepSeek 简介 | 有队列时逐本处理，受每日费用上限约束 |
| 搜索预热 | 加载向量矩阵、模型，跑一次空查询 | 启动时一次 |

整理和早报生成是按需开的线程。服务里同一时刻只允许一个整理在跑；但命令行的 `cli.py organize` 和 `update_pipeline.py` 是另一个进程，不受这把锁约束，所以别在服务正在整理时再从命令行整理。

## 数据：一个 SQLite 文件

所有状态都在 `data/library.db`：书、文件、标记、进度、外部评分、AI 缓存、整理记录、早报。向量另存一个 numpy 文件，因为两万本 × 1024 维的矩阵整块读进内存做点积最快。

多线程写同一个 SQLite 文件，规则是：

- 所有写入走 `database.write_tx()`：`BEGIN IMMEDIATE` 开事务，在入口就排队，不会在中途升级锁时死锁。
- 读连接取完数据立刻关掉；**持着连接时绝不发网络请求、不搬文件**。外部评分线程先读出要查的书、关连接、去问豆瓣，拿到结果再开一个短写事务存进去。

这两条的来由见 [ADR 0001](adr/0001-sqlite-write-tx-and-no-io-under-conn.md)。

结构变化用编号迁移管理（`backend/migrations.py`），每次启动检查 `PRAGMA user_version`，按顺序补上缺的版本，每个版本在一个事务里完成。

## 前端：没有构建步骤

`frontend/index.html` 加 `frontend/assets/js/` 下三十几个原生 ES 模块，浏览器直接加载，没有打包、没有框架。类型检查靠 JSDoc 注释加 TypeScript 的 `checkJs`，在 `scripts/verify.sh` 里跑。

这样改一行 JS 刷新就生效，不用装 Node 依赖树。代价是要自己守住模块之间的依赖方向，测试 `tests/test_frontend_imports.py` 和 `tests/test_frontend_structure.py` 负责检查。见 [ADR 0002](adr/0002-zero-build-esm-and-checkjs-gate.md)。

## 手机：原生外壳包同一个网页

iPhone 和 Android app 都是一个 WebView 加一层原生代理：

```text
WebView 里的网页 ──library://app/...──▶ 原生代理 ──HTTP + lib_token Cookie──▶ 书库服务
                                          │
                                          ├─ 连不上 ─▶ 离线存储里有就用离线的
                                          └─ 阅读进度存不上 ─▶ 进本地队列，重连后回传
```

- 网页不用知道口令，口令存在 Keychain（iOS）或 Keystore 加密（Android）里，由原生层加到每个请求上。
- 一个服务可以有好几个地址（局域网、Tailscale）。app 用免口令的 `/api/ping` 探出哪个能连上，再把口令发过去。
- 整本下载的书和看过的页面存在手机上，断网时照常能读。离线期间的进度在重新连上后回传：服务回 2xx、400、404 才算处理完，其他状态留在队列里下次再试。
- 离线时 app 每隔一段时间探测一次服务，间隔从 10 秒逐步放宽到 5 分钟；网络切换时立即探测。

网页的阅读器、双语对照、搜索都只写一遍，三端共用。见 [ADR 0004](adr/0004-ios-scheme-proxy-and-serialized-offline-store.md) 和 [ADR 0005](adr/0005-android-webview-shell-and-fetch-bridge-for-post.md)。

## 原生加速

`backend/native/` 下有两块 macOS 原生代码，由 `scripts/build_native.sh` 编译：

- `libmacbookai.m`（Objective-C 动态库，Python 用 `ctypes` 调用）：PDFKit 渲染 PDF 页面、提取文字，Vision 识别扫描版 PDF 的文字。
- `apple_translate.swift`：调用 macOS 26 自带的翻译框架，作为一个离线翻译引擎。

## 外部服务都是可选的

不配任何密钥时，整理、搜索（关键词加本机向量）、推荐、阅读、手机访问全部可用。配了之后多出：

| 服务 | 增加的能力 |
|---|---|
| 豆瓣、Google Books、Open Library | 评分、书评、补简介，影响经典度和排序 |
| DeepSeek | AI 精排、今晚页一句话找书、书目整理、简介重写、早报、翻译 |
| Claude | 翻译 |

DeepSeek 的花费按天记账，搜索和翻译合计超过每日上限（默认 5 元）就自动停用，退回不花钱的路径。

## 取舍

| 选择 | 换来的 | 付出的 |
|---|---|---|
| 一个进程、标准库 HTTP | 依赖少，`./start.sh` 就能跑，出错栈短 | 没有现成的中间件，口令、限流、错误格式都自己写 |
| SQLite 单文件 | 备份就是拷文件，读并发好 | 写入只能串行，规模上限在单机；书库预计最多到二十万本左右，在这个范围内够用 |
| 向量存 numpy、整块算 | 两万本一次查询几毫秒，不需要向量数据库 | 新书要重新编码再写回整个文件 |
| 零构建前端 | 改完刷新即生效 | 模块依赖要靠测试约束 |
| WebView 外壳 | 阅读器只写一遍 | 原生体验有限，离线逻辑要在 iOS 和 Android 各写一份 |

## 相关

- [搜索与推荐原理](explanation-search-and-recommend.md)
- [整理与补全原理](explanation-organize-and-enrich.md)
- [HTTP 接口参考](reference-http-api.md)
- [数据模型参考](reference-data-model.md)
- [架构决策记录](adr/)
