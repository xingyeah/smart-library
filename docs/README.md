# 文档

文档按你要做的事分成四类：第一次用看教程，要完成一件具体的事看操作指南，查参数和字段看参考，想知道为什么这样设计看原理。

## 教程

- [入门：十分钟搭起自己的书库](tutorial-getting-started.md)：安装、启动、搜索、阅读，在手机上打开
- [每日思想早报上手](briefing-guide.md)

## 操作指南

- [如何把书库装到另一台 Mac 上](howto-install-on-new-mac.md)：全新安装或整库搬迁、自动启动、更新
- [如何导入一批新书](howto-import-books.md)：收件箱、分类改名、入库、修书名
- [如何在手机和平板上用书库](howto-phone-access.md)：局域网口令、Tailscale、iPhone 和 Android app、离线阅读
- [日常维护](howto-maintenance.md)：重启服务、备份恢复、撤回整理、外部评分进度、重建向量、AI 花费
- [如何改动和验证代码](howto-develop.md)：`verify.sh`、代码规范门禁、搜索和推荐的离线评估

## 参考

- [配置参考](reference-config.md)：环境变量、`local/config.json` 的每个键
- [命令行参考](reference-cli.md)：`backend/` 和 `scripts/` 下的每个命令
- [HTTP 接口参考](reference-http-api.md)：全部接口、参数、口令和错误码
- [数据模型参考](reference-data-model.md)：每张表、关键字段的取值、`data/` 目录
- [早报参考](briefing.md)：早报的命令、配置、表结构和接口
- [术语表](../GLOSSARY.md)

## 原理

- [系统架构](explanation-architecture.md)：一个进程、一个 SQLite 文件、三端共用一套接口
- [搜索与推荐原理](explanation-search-and-recommend.md)：两路召回、打分、四个找书入口、兴趣推荐
- [整理与补全原理](explanation-organize-and-enrich.md)：去重、硬链接归档、回滚与拆分、外部评分、经典度

## 设计决策与方案

- [架构决策记录（ADR）](adr/)
  - [0001 SQLite 写入串行化，不持连接做 I/O](adr/0001-sqlite-write-tx-and-no-io-under-conn.md)
  - [0002 零构建前端与 checkJs 门禁](adr/0002-zero-build-esm-and-checkjs-gate.md)
  - [0003 后台任务模块与只减不增的测试](adr/0003-flat-jobs-module-and-ratchet-tests.md)
  - [0004 iOS 自定义 Scheme 代理与串行化离线存储](adr/0004-ios-scheme-proxy-and-serialized-offline-store.md)
  - [0005 Android WebView 外壳与 POST 桥接](adr/0005-android-webview-shell-and-fetch-bridge-for-post.md)
  - [0006 早报的双池与引用锚定](adr/0006-daily-briefing-dual-pool-and-grounding.md)
  - [0007 Android app 内嵌 Tailscale 节点](adr/0007-embedded-tailscale-node.md)
- [设计稿](designs/)：iPhone app、Android app、搜索 V2 等
- [架构审视与系统优化方案](架构审视与系统优化方案.md)
- 仓库根目录的方案文档：同书归并与误合并拆分、推荐算法重构、代码规范重构，见 [README 的相关文档](../README.md#相关文档)
