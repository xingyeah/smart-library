---
# gstack: design-md-format=spec
name: My Smart Library（我的智能图书馆）
description: Nocturnal Scriptorium × Broadsheet Folio — 桌面暗室指挥台与移动矿物纸双场景衔接的安静、锐利私人书房与每日思想早报系统。
colors:
  primary: "#E6F23A"
  on-primary: "#14150A"
  background: "#141517"
  surface: "#1B1C20"
  surface-card: "#212328"
  border: "#2D3038"
  text: "#ECEAE2"
  text-muted: "#B8BAC2"
  text-dim: "#9296A1"
  accent: "#0E7C70"
  on-accent: "#FFFFFF"
  paper-bg: "#F9F9F7"
  paper-surface: "#FAF9F5"
  paper-border: "#E2E2DC"
  paper-text: "#141619"
  paper-text-muted: "#4A505B"
  paper-text-dim: "#5D626D"
  success: "#34D399"
  warning: "#F59E0B"
  error: "#FB7185"
  info: "#38BDF8"
typography:
  display:
    fontFamily: "'Source Serif 4', 'Noto Serif SC', 'Songti SC', Georgia, serif"
    fontWeight: 600
    fontSize: "clamp(1.75rem, 3.2vw, 2.75rem)"
    letterSpacing: "-0.015em"
  body:
    fontFamily: "'Literata', 'Noto Serif SC', 'Songti SC', Georgia, serif"
    fontSize: "1rem"
    lineHeight: 1.72
  ui:
    fontFamily: "'Switzer', 'Noto Sans SC', 'PingFang SC', sans-serif"
    fontSize: "0.9375rem"
    lineHeight: 1.55
  label:
    fontFamily: "'Switzer', 'Noto Sans SC', sans-serif"
    fontSize: "0.75rem"
    letterSpacing: "0.025em"
  mono:
    fontFamily: "'JetBrains Mono', ui-monospace, SFMono-Regular, monospace"
    fontFeature: tnum
rounded:
  sm: 4px
  md: 8px
  lg: 10px
  full: 9999px
spacing:
  xs: 4px
  sm: 8px
  md: 16px
  lg: 24px
  xl: 32px
  2xl: 48px
components:
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.on-primary}"
    rounded: "{rounded.sm}"
  button-primary-hover:
    backgroundColor: "#D4E02A"
  input:
    borderColor: "{colors.border}"
    rounded: "{rounded.md}"
  card:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.lg}"
  nav-link:
    textColor: "{colors.text-muted}"
---

# My Smart Library（我的智能图书馆）& 每日思想早报

## Overview

- **Creative North Star:** 「安静、锐利、有自己思想秩序的私人书房」——一秒扫清全局，再沉入每日思想早报与双语藏书精读，无信息焦躁感。
- **Product context:** 个人全栈私有书库管理与沉浸式双语阅读工作台，叠加「每日思想早报（Daily Briefing）」AI 跨域导读与私有馆藏关联推荐；主要使用者为重度深度阅读与长文研究者。
- **Mode per surface:**
  - 书库工作台 / 设置 / 命令检索 (`home.css`, `main.css`): **Operate**（桌面快速扫描、快捷键筛选与批量管理）
  - 每日思想早报 (`#view-briefing`): **Read + Operate**（有限定额折页导读 + 一键关联私有书库/想读）
  - 沉浸式双语阅读器 (`reader.css`): **Read**（无干扰双栏对照与 TOC 检索）
- **Reference sites:** Matter (`https://www.getmatter.com/`), Noema Magazine (`https://www.noemamag.com/`), Marginalia (`https://www.marginaliaapp.com/`), The Browser (`https://thebrowser.com/`), Readwise Reader (`https://readwise.io/read`).
- **Key characteristics:**
  - 双极性固定场景色彩：桌面端（`>=769px`）永远是黑曜石暗室指挥台，移动端（`<=768px`）永远是日光矿物纸阅读室，两者通过同一套字体脊柱与 `1px` 刻度秩序维持产品统一性。
  - 早报取消三列对称卡片网格与无限瀑布流，改为「通栏思想主线 + 70/30 馆藏共鸣边注」有限 5 条折页账本。
  - 彻底清除阅读器残留的紫靛色（`#818cf8` / `#4f46e5`）及所有霓虹光晕。

## Colors

- **Strategy:** **Restrained · 双场景固定极性（不随 `prefers-color-scheme` 混切）** — 颜色只用于明确的功能焦点、状态语义与行动信号。
- **Light or dark:**
  - **Desktop Command Dark (`>= 769px`, `home.css`)**: `--bg: #141517`、elevated `#1B1C20`、card `#212328`、hover `#26282E`、border `#2D3038`；正文字色暖骨白 `#ECEAE2`、次级 `#B8BAC2`、元数据 `#9296A1`（经 AA 检测 `>= 4.5:1` on `#1B1C20`）；唯一高对比锐利焦点色 `#E6F23A`（搭配墨黑字 `#14150A`），选中弱底 `rgba(230, 242, 58, 0.14)`。
  - **Mobile Mineral Light Paper (`<= 768px`, `main.css` / `tonight.css`)**: `--bg: #F9F9F7`（矿物微暖纸面，非奶油黄与冷灰）、surface `#FAF9F5`、ground `#F1F1ED`、border `#E2E2DC`；碳黑字 `#141619`、次级 `#4A505B`、元数据 `#5D626D`；主强调色为图书馆铜绿 `#0E7C70`（hover `#0A6359`，白字 `#FFFFFF`，选中弱底 `rgba(14, 124, 112, 0.09)`）。
  - **Reader Overlay (`reader.css` 去紫化映射)**:
    - `dark`: `--r-bg: #111214`, `--r-paper: #16181C`, `--r-accent: #E6F23A`（替换旧 `#818cf8`）
    - `light`: `--r-bg: #F4F4F0`, `--r-paper: #FAF9F5`, `--r-accent: #0E7C70`（替换旧 `#4f46e5`）
    - `sepia`: `--r-bg: #EFE6D5`, `--r-paper: #F8F1E4`, `--r-accent: #9A4B26`
    - `green`: `--r-bg: #DCEDC8`, `--r-paper: #E8F5E9`, `--r-accent: #2E7D32`
    - 要求四套主题下的控件（按钮/chips）通过作用域 CSS 变量继承当前纸面色板，不复用全局暗底色。
  - **Semantics:** 成功 `#34D399`（暗）/ `#047857`（亮）、警告 `#F59E0B` / `#9A4A06`、错误 `#FB7185` / `#BE123C`、检索/共鸣 `#38BDF8` / `#0369A1`。语义状态一律搭配文字标签或小圆点，不做纯色盲区分。

## Typography

所有字体均于 2026-12-16 通过 Google Fonts / Fontshare 实时核验授权并完成中英混排预览：
- **Display（早报刊头 / 导读标题 / 详情主书名）:** `Source Serif 4`（Google Fonts, `opsz 8..60`, 600, SIL OFL 1.1）+ `Noto Serif SC`（Google Fonts, 600/700, SIL OFL 1.1）。正体直立排印，中文与拉丁笔画粗细自然咬合；若需局部更窄报刊刊头，文档仅保留 `Instrument Serif` 作特定刊头备选（`Newsreader` 明确禁用）。
- **Body · Longform（阅读器正文 & 早报导读段落）:** `Literata`（Google Fonts, `opsz 7..72`, 400–600, SIL OFL 1.1）+ `Noto Serif SC`（400）。基础字号 `16px`，`line-height: 1.72`，单栏最大行宽 `62ch–65ch`。
- **Body / UI & Label（书库表格、导航树、Chips、按钮、表单）:** `Switzer`（Fontshare `v2/css`, 400–600, ITF Free Font License）+ `Noto Sans SC`（Google Fonts, 400–600, SIL OFL 1.1），替代裸露 `-apple-system` 主栈（系统字体仅放栈尾兜底）；全部功能性 UI 标签最小字号 `>= 12px`，移动端正文与控件字号清晰易读。
- **Mono（期号、域名·阅读时长、页码进度、`⌘K` 键帽、FTS5 耗时）:** `JetBrains Mono`（Google Fonts, 400/600, SIL OFL 1.1），强制 `font-variant-numeric: tabular-nums`。
- 标题统一开启 `text-wrap: balance`。

## Layout

- **Desktop (`>= 769px`, `home.css`):** 三栏可调宽度工作台（左栏树 `§01–§03` + 中栏主工作区 + 右栏私有卷宗抽屉 `320px–380px`）+ 顶部导航与命令行建议条（`cmd-suggest`）+ 底部 `28px` 遥测状态刻线（`home-status`）。
- **Daily Briefing（桌面 `#view-briefing`）:**
  - 「通栏思想主线 + 有限 5 条折页账本」，每行采用非对称 `70% / 30%` 拆分（左：元信息 + 标题 + 摘要；右：`1px` 竖线分隔「↳ 馆藏共鸣边注」直链藏书/想读角标）。
  - 窄屏容器（`@container (max-width: 620px)` 或 `<= 768px`）下自动把边注折叠至导读条目下方。
  - 已读条目前端保留静音低透明度与轻量划线，不靠小红点或未读角标制造焦虑。
- **Mobile (`<= 768px`, `main.css` / `tonight.css`):** 单列流式矿物纸，顶部为无胶囊下划线 Tabs。**硬兼容性红线**：移动端定位严禁使用 `inset:` 等现代简写及大面积磨砂模糊背景，必须使用常规流或显式 `top/right/bottom/left` 以兼容旧版手机 WebView；所有可点击导航与按钮在移动端保持 `min-height: 44px`。
- **Spacing:** `4px` 基准倍数（`4 / 8 / 12 / 16 / 24 / 32 / 48px`）。正文严禁通栏撑满屏幕。

## Elevation & Depth

- **1px Structural Hairlines First:** 模块边界、三栏分隔与早报折页条目优先使用 `1px solid var(--border)` / `var(--border-soft)` 与轻微表面明暗阶梯（`#141517` → `#1B1C20` → `#212328`）构建层次。
- **No Glowing Edges & Wide Shadows:** 禁止 `28px+` 弥散框影叠加细边框（`gpt-thin-border-wide-shadow`）以及任何零偏移彩色发光（`box-shadow: 0 0 Npx var(--accent)`）。仅命令建议浮层可使用带向下物理偏移的克制阴影。

## Shapes

- 仅允许锐利、分级的几何圆角：`4px`（按钮、标签、Chips、列表选中底、封面缩略图）、`8px`（输入框、文档卡片容器）、`10px`（主工作台/阅读器外壳）。
- **禁止统一大圆角胶囊**和**嵌套卡片**（卡套卡）。嵌套子元素严格遵循 `innerRadius = outerRadius - padding`。
- 选中态使用 `--accent-soft` 背景着色与 `--accent-text` 高亮，不使用圆角卡片侧边粗彩条（`border-left: 2–3px` + `border-radius`）。

## Components

- **Primary / Secondary / Ghost Buttons:** Primary 在桌面为 `#E6F23A` + `#14150A`、在移动为 `#0E7C70` + `#FFFFFF`；所有按钮必须具象动词命名，包含 `:hover`（仅在 `(hover: hover) and (pointer: fine)` 生效）、`:focus-visible`、`scale(0.985)` 按压反馈和 `:disabled`（`opacity: 0.45`, `cursor: not-allowed`）。
- **Dossier Drawer (`home-detail`):** 点击早报导读或馆藏行同步右侧卷宗（封面 + 标题 + 作者 + 进度 + 共鸣理由 + 个人批注 + 一键跳读）。
- **Search / Generating Input:** 带有清晰 `⌘K` 键帽提示；`.is-searching::after` 仅在真实请求进行中激活，结束后停止。
- **States Contract:** 每个主视图（`#view-briefing`、书库、阅读器）必须完整覆盖 Empty（温和空状态 + 明确主行动）、Loading（真实骨架或 `…` 文本 + 底边脉冲）、Error（具体故障与直连/回退提示）与 Long-Content（安全截断与换行）四态。

## Do's and Don'ts

- **Do:** 保留旧版手机 WebView 兼容性（无 `inset:`）；保持单 CSS 文件 `<= 500` 行；在桌面端把每个早报导读关联至真实 SQLite 馆藏书籍；全站对齐 `color-scheme`、`::selection`、`accent-color`。
- **Don't:** 不引入 3 列均等 SaaS 特性卡片；不在标题上方添加大写 kicker 漂浮标签；不把系统字体作为首选展示/正文字体；不恢复 `reader.css` 的 `#818cf8` / `#4f46e5` 紫靛色；不对高频率目录/键盘操作加任何延时动效；不在正文滥用大量 `——` 破折号；不显示「加载更多」或未读数字角标破坏有限早报秩序。

## Motion

- **Approach:** **Minimal-functional（Product Motion Gate 严格门控）**
- **Gate:**
  - `100+/天` 或快捷键直达交互（左栏树、早报行选中切换、`⌘K` 命令面板开启）：**0ms 瞬间响应**（仅鼠标悬停色 `120ms` 入 / `90ms` 出，严格包裹于 `@media (hover: hover) and (pointer: fine)`）。
  - `数十次/天` 定向切换（右侧 `Book Dossier` 内容切换、阅读器主题与进度线、想读/已读状态确认）：`orient` / `confirm` 克制动效。
- **Properties & Curves:** 仅动画 `transform`、`opacity` 与主题色过渡，严禁 `transition: all`、`scale(0)` 或 `ease-in`。使用 Web Animations API（切换前调用 `.getAnimations().forEach(a => a.cancel())` 防连点堆叠）与 `cubic-bezier(0.16, 1, 0.3, 1)`。
- **Durations:** Hover/Press `90ms–120ms`；Dossier 内容 `translateY(6px→0) + opacity` `180ms`；阅读器进度 `scaleX`（`transform-origin: left`）与换肤 `220ms–240ms`。
- **Reduced Motion:** CSS `@media (prefers-reduced-motion: reduce)` 与 JS `matchMedia('(prefers-reduced-motion: reduce)').matches` 同时禁用一切位移/缩放/脉冲动画。
- **The one authored moment:** 正在执行 AI 合成或检索时的 `.is-searching::after` 底边 `2px` 滑行刻线（仅在真实加载期间运行，完成即停）。

## 墨水屏（Android「墨水屏模式」）

仅在 `<html class="eink">` 时生效，由 Android app 设置页的开关控制；关闭时手机、iOS 和桌面不受影响。样式集中在 `eink.css`，交互见 `docs/designs/eink-mode.md`。

- **颜色：** 只用纯白 `#FFFFFF` 底和纯黑 `#000000` 字、线。次级文字也用纯黑，层级靠字号、字重和留白区分，不用灰字、浅底色和半透明（墨水屏会抖动成网点并留残影）。封面和书内插图保留彩色。
- **选中态：** 黑底白字，代替浅色弱底。主按钮同样是黑底白字，次级按钮是白底黑字加 `1px` 黑边。
- **层次：** 只用 `1px` 黑线，禁止任何阴影、模糊和半透明遮罩；弹层直接盖在页面上，用黑边框分隔。
- **动效：** 全部为 0ms，包括过渡、动画、平滑滚动、按压缩放和跟手拖动。一次操作只引起一次刷新。
- **阅读器：** 按屏翻页、整行对齐，隐藏主题选择。

## Decisions Log

| Date | Decision | Rationale |
|---|---|---|
| 2026-12-16 | Initial design system created & verified via `/design-consultation` + `/design-review` + `/design-motion` | 结合 Matter/Noema/Marginalia/The Browser 调研、Claude 子代理与 DeepSeek 双视角评审；经 HTML 预览实测并修复 6 项视觉与 AA 对比度问题（`--text-dim` 提至 `#9296A1`，Primary Display 定为 `Source Serif 4`），按 Product Motion 门控补齐微动效并经 `gstack-design-lint` 零动效违规验证。 |
| 2026-12-25 | 新增「墨水屏」一节，作为双场景极性之外的第三套配色 | 最低支持 iReader Smart 5C（Android 11，WebView 低于 84）；灰字、浅底和动效在墨水屏上发虚、留残影 |
