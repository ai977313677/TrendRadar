# TrendRadar 定制化改造技术方案（含 APP 协同设计）

> 版本：v2.1（2026-12-02，合并 APP feat/v1.1.2 分支结论后重写；建议提交 git 保存，沙箱会回收未跟踪文件）
> 仓库：TrendRadar fork（/workspace，Python）；APP：trendradar-mobile-app（/workspace/trendradar-mobile-app，Capacitor 安卓壳，feat/v1.1.2 = V184-V187）
> 总原则：**展示归展示、AI 归 AI，逐源控制；仓库只出数据；JSON 是 APP 的唯一数据契约，DOM 抓取退役。**

## 一、背景与目标

上游 TrendRadar 是"标题级热点趋势聚合"：采集热榜 + RSS → 关键词/AI 筛选 → AI 分析（仅基于标题元数据，不读正文）→ HTML 报告 + 推送。

定制目标：

1. **按环节选模型**：AI 筛选用便宜模型，AI 分析用好模型，支持多厂商（不同 api_key / api_base）。
2. **逐源参与控制**：每个信息源独立配置是否参与展示、筛选、分析（source_policy）。
3. **静态 JSON 接口**：输出 index.json 供 APP 消费，替代 APP 现有的 DOM 抓取。
4. **调度**：每天早/午/晚三次 AI 分析，其余时间只采集+筛选+出报告，全程不推送。

不在仓库做的：对单个源的独立深度分析（APP 端手动触发，用 APP 内配置的模型）。

## 二、部署与分支模型

**部署形态：自己的服务器**（cron/systemd 每小时触发 `python -m trendradar`），不用 GitHub Actions。
- 7 天试用/签到逻辑 100% 位于 crawler.yml workflow 内，Python 本体零试用期代码（已 grep 验证），自部署零影响；
- deploy-editor.yml 不需要，忽略或删除；
- `version` 文件不改（版本检查指向上游，作为"上游有新版"的信号）。

```bash
git remote add upstream https://github.com/sansan0/TrendRadar.git
git fetch upstream
# master 只做上游镜像（--ff-only）；定制全部在 custom 分支
git switch -c custom
```

同步上游：master `--ff-only` → custom `merge master`；开启 `rerere`；同步后 `git diff upstream/master -- config/`、`uv sync --frozen`、`--doctor`、unittest。

## 三、APP 现状与结合问题根源（探索结论）

APP = Capacitor 7 壳，远程加载 TrendRadar 站点（xhs.miaokit.tech），注入 shell.js 整页替换自建 4 tab（dash/ai/rank/src），外链进重排阅读器（稍后阅读/收藏/批注/WebDAV 同步/离线转码/翻译）。

**APP 对 TrendRadar 的全部依赖面**（全部集中在 www/shell.js 的 extractGroup/extractAll）：

| 依赖 | 现状 | 问题 |
|---|---|---|
| DOM 契约 | 5 个 data-region + 几十个 class + `data-rank-timeline` 内嵌 JSON | 上游改 html.py 就断，最脆弱 |
| AI 块 | `.ai-block-content` 取 innerHTML 原样渲染 | HTML 字符串契约 |
| 历史回看 | fetch `/html/` 目录页 + 正则解析 href；历史页正则 `/html/(\d{4}-\d{2}-\d{2})/(\d{2}-\d{2})\.html`（shell.js:6031） | 脆、慢、503 |
| 生成时间 | body 前 4000 字符正则启发式 | 不可靠 |
| 搜索热榜/信源 | 已撤销 | 无结构化数据做不了 |
| 站点根 | 硬编码 https://xhs.miaokit.tech | 无碍 |
| 本地功能（稍后阅读/收藏/批注/WebDAV/RssDb） | 不经过服务端 | 不受本方案影响 |

**APP 内存模型**（extractAll 产物）：`{generatedAt, stats, news, hotlist, rss, sources, aiBlocks}`；组=`{name, count, items[]}`；条目九字段 = title/url/source/rank/trend/time/count/rankTimeline/rankSource。APP arch.md 松耦合约束："视图只依赖 DATA 条目数组结构，只需替换 DATA 来源，视图层不动"。

**feat/v1.1.2 关键变化**：
- V184/V185（R1 导航重构终版）：「分类整合」= 热榜+RSS 改名合并（**绝不合池重分组**，用户锁定口径）；信源筛选直接用 `DATA.sources[].name` 做持久化 key（删"全部"）→ **组名必须稳定、唯一、适合做 key**。
- V186/V187（R2 RSS 订阅源管理）：APP 端新增本地 `RssDb`（rss.db）+ 添加/删除订阅源管理页；规划 R3-R6（本地拉取解析/OPML/手动刷新/feeds.json 上云）**明确与 index.json 完全解耦** → APP 的 RSS 订阅走本地 + WebDAV，不依赖 TrendRadar 的 RSS 数据。
- DOM 提取器 extractGroup/extractAll 与 v1.1.1 逐字节一致，尚未消费 JSON。

## 四、协同架构

```
TrendRadar 服务端                    APP
──────────────                     ────────────────────────────
每次运行 ──┬─ index.html    →      浏览器用户（APP 不再消费）
           ├─ index.json    →      APP 看板/热榜 tab（替代 DOM 抓取）
           ├─ json/history.json →  APP 历史清单（替代目录页正则）
           ├─ json/<日期>/<时分>.json → APP 历史回看快照
           └─ html/...      →      保持不动
APP 本地链路（稍后阅读/收藏/批注/WebDAV/RssDb/转码）继续走自己的通道，不经服务端。
```

- **JSON 是唯一数据契约**；DOM 契约（data-region/class/innerHTML/目录页正则/时间启发式）进入退役清单。
- APP 端收益：删 ~400 行 DOM 提取器与正则；上游随便改 HTML 不影响 APP；"搜索热榜/信源文章"可用本地缓存 JSON 复活。
- 仓库端成本：仅 json_exporter 按契约输出（见第七节）。
- 过渡期：APP 保留 DOM 抓取作兜底，JSON 优先（fetch 失败回落旧逻辑），稳定 1-2 周后删 DOM 代码。

## 五、改造 1：模型档案与角色绑定

配置（config.yaml）：

```yaml
ai:
  model: "deepseek/deepseek-v4-flash"   # 旧字段兜底
  api_key: ""
  api_base: ""
  profiles:
    cheap:
      model: "deepseek/deepseek-v4-flash"
      api_key_env: "DEEPSEEK_API_KEY"
      max_tokens: 2000
      temperature: 0.7
    strong:
      model: "openai/gpt-4o"
      api_key_env: "OPENAI_API_KEY"
      api_base: "https://api.openai.com/v1"
      max_tokens: 8000
    local:
      model: "ollama/qwen2.5:14b"
      api_base: "http://localhost:11434"
  roles:
    filter: "cheap"        # AI 筛选
    analysis: "strong"     # AI 分析
    translation: "cheap"   # AI 翻译
```

解析规则：

1. `roles.<role>` 指向 profiles 档案 → 档案覆盖生成该环节配置；
2. 未写/档案不存在 → 回退旧字段（上游行为），异常时警告；
3. key 优先级：`api_key` 字面量 > `api_key_env` 环境变量 > 全局回退；
4. 档案可覆盖 `model/api_key/api_key_env/api_base/temperature/max_tokens/timeout/num_retries/fallback_models/extra_params`，未覆盖键沿用全局 ai 段。

代码落点：

| 文件 | 改动 |
|---|---|
| core/loader.py `_load_ai_config`（L370 附近） | 加载 PROFILES、ROLES |
| 新增 `resolve_ai_config(ai_config, role)` | 按角色合并配置 |
| ai/filter.py L46 / ai/analyzer.py L107 / ai/translator.py L57 | 三处构造前按角色 resolve |
| commands/doctor.py L148 | --doctor 逐档案连通性校验 |

AIClient 本身不动。

## 六、改造 2：source_policy 逐源参与控制

配置（集中式，按源 ID 索引）：

```yaml
source_policy:
  platforms:
    toutiao: { display: pinned, filter: false, analysis: false }
    weibo:   { display: main,   filter: true,  analysis: true  }
    cls-hot: { display: main,   filter: true,  analysis: false }
  rss:
    hacker-news: { display: main,   filter: true,  analysis: true }
    ruanyifeng:  { display: pinned, filter: false, analysis: false }
```

字段语义：

| 字段 | 取值 | 行为 |
|---|---|---|
| display | main | 只进主区（热榜/RSS tab），筛选命中才显示 |
| | pinned | 只进"独立展示" tab（整榜原样），主区不出现 |
| | both | 两边都出现（上游现状） |
| | hidden | 报告不展示，数据照常采集，仍参与筛选/分析 |
| filter | bool | false = 不进 AI/关键词筛选 |
| analysis | bool | false = 筛选命中不进 AI 分析 |

数据流：采集永远全量 → 筛选（filter）→ 分析（analysis）→ 展示（display）。

优先级与兼容：

1. policy 配置过的源以其为准；未配置 = 上游默认行为；
2. display.standalone 保留兼容，与 policy 冲突时 policy 优先；
3. enabled 仍是采集总开关；
4. 边界：filter:false 的源不进仓库分析（分析只消费筛选结果），深度分析由 APP 完成。

代码落点：

| 文件 | 改动 |
|---|---|
| 新增 core/source_policy.py（~80 行） | policy_for() / excluded_from_filter() / excluded_from_analysis() / display_of() |
| __main__.py | 流水线前按 policy 分流 pinned/hidden/main |
| ai/filter_pipeline.py `_collect_pending_news/_rss`（L276-303 附近） | 跳过 filter:false 源（各 ~5 行） |
| ai/analyzer.py | 传入前剔除 analysis:false 源（函数不动） |

## 七、改造 3：JSON 导出（契约 v3，1:1 对齐 APP DATA 模型）

配置：`storage.formats.json: true`（默认 false，不影响上游）。

**输出四件**：

| 文件 | 内容 | APP 用途 |
|---|---|---|
| `output/index.json` | 最新快照 | 4 个 tab 主数据 |
| `output/json/history.json` | `{generatedAt, runs: [{date, time, path}...]}` 每次运行追加 | 历史清单（替代目录页正则） |
| `output/json/YYYY-MM-DD/HH-MM.json` | 每次运行的完整快照（与 html/ 归档结构镜像） | 历史回看（APP 端 shell.js:6031 正则同步改 .json） |
| 生命周期 | 与 html/ 归档同一套清理策略 | 防膨胀 |

**契约原则：顶层 shape 与 APP `extractAll()` 的 DATA 产物 1:1**，APP 端零映射、零视图改动：

```json
{
  "generatedAt": "12-01 08:33",
  "generatedAtIso": "2026-12-01T08:33:00+08:00",
  "reportMode": "current",
  "stats": [ { "label": "热榜总量", "value": "120" } ],
  "news":   [ { "name": "微博热搜", "count": 3, "items": [ { } ] } ],
  "hotlist": [ { "name": "AI", "count": 6, "items": [ {
      "title": "", "url": "", "source": "微博热搜", "rank": 3,
      "trend": [7,30], "time": "07:30", "count": 5,
      "rankTimeline": [[7,30],[8,33]], "rankSource": "weibo",
      "sourceId": "weibo", "sourceType": "hotlist", "isNew": false,
      "relevanceScore": 0.92, "firstSeenAt": "", "lastSeenAt": "", "appearCount": 5 } ] } ],
  "rss":    [ { "name": "Hacker News", "count": 10, "items": [ {
      "title": "", "url": "", "source": "Hacker News", "rank": null,
      "trend": null, "time": "08:00", "count": 1, "rankTimeline": null, "rankSource": "hacker-news",
      "sourceId": "hacker-news", "sourceType": "rss",
      "publishedAt": "", "author": "" } ] } ],
  "sources": [ { "name": "知乎", "count": 20, "items": [ { } ] } ],
  "aiBlocks": [
    { "title": "核心趋势", "content": "纯文本……" },
    { "title": "情绪与争议", "content": "纯文本……" },
    { "title": "关键信号", "content": "纯文本……" },
    { "title": "RSS 洞察", "content": "纯文本……" },
    { "title": "展望与策略", "content": "纯文本……" }
  ]
}
```

字段说明：
- `news/hotlist/rss/sources` = 组数组，组 = `{name, count, items[]}`（对应 APP 的 new_items/hotlist/rss/standalone 四个 data-region）；**组名必须稳定、唯一**（V185 起 APP 用 `sources[].name` 做持久化筛选 key）。
- 条目前九字段 = APP `extractGroup` 的 item 九字段（title/url/source/rank/trend/time/count/rankTimeline/rankSource），`rankTimeline` 维持 `[[hh,mm],...]`；后七字段（sourceId/sourceType/isNew/relevanceScore/firstSeenAt/lastSeenAt/appearCount）为 APP 预留：独立源分析按 sourceId 过滤、搜索建索引用，APP 暂不消费。
- `aiBlocks` = AIAnalysisResult 五板块转 `{title, content}` 纯文本对（替代 innerHTML 契约，APP 改文本渲染）。
- `isNew` 替代 new_items DOM 区语义；`stats` = 统计卡 label/value 对数组。
- `sources` = display:pinned 的源整榜（不受 UI 截断影响——JSON 无 UI 上限）。
- RSS 说明：APP 订阅已本地化（RssDb，R3-R6 与 index.json 解耦），JSON 的 rss 区块保留用于筛选/分析/洞察，不为 APP 做额外设计。

代码落点：新增 report/json_exporter.py（~200 行，单向转换）；StorageManager 加 save_json_report；__main__.py HTML 后加一行调用。

## 八、改造 4：调度（纯 YAML）

`schedule.preset: "custom"` + timeline.yaml custom 段：

```yaml
custom:
  default:
    collect: true
    analyze: false
    ai_mode: "current"
    push: false
    report_mode: "current"
    once: { analyze: false, push: false }
  periods:
    morning: { name: "早间分析", start: "07:00", end: "09:00", analyze: true, ai_mode: "current", report_mode: "current", once: { analyze: true, push: false } }
    noon:    { name: "午间分析", start: "12:00", end: "14:00", analyze: true, ai_mode: "current", report_mode: "current", once: { analyze: true, push: false } }
    evening: { name: "晚间汇总", start: "18:00", end: "21:00", analyze: true, ai_mode: "daily",  report_mode: "daily",  once: { analyze: true, push: false } }
  day_plans:
    all_day: { periods: ["morning", "noon", "evening"] }
  week_map: { 1: all_day, 2: all_day, 3: all_day, 4: all_day, 5: all_day, 6: all_day, 7: all_day }
```

效果：每小时采集+筛选（便宜模型）+出 HTML/JSON；早/午/晚窗口 once.analyze 去重各跑一次好模型分析；推送全关。服务器 cron 每小时触发，窗口判断由 schedule 引擎完成。

## 九、APP 端改造清单（trendradar-mobile-app，二期实施）

| # | 改动 | 说明 |
|---|---|---|
| 1 | 新增 data-client.js | fetch SITE+/index.json + /json/history.json；失败回落现有 DOM 提取 |
| 2 | DATA 接入 | 契约 1:1 对齐 DATA 模型 → **零映射、视图层零改动**；仅 aiBlocks 从 innerHTML 改文本渲染 |
| 3 | 历史回看 | 改读 history.json + json/<date>/<time>.json；同步改 shell.js:6031 路径正则为 .json |
| 4 | 生成时间 | 直接读 generatedAt/generatedAtIso，删文本启发式 |
| 5 | 独立源分析 | 按预留字段 sourceId/sourceType 过滤 hotlist/rss/sources → APP 内 LLM 分析 |
| 6 | （可选）复活搜索热榜 | 本地缓存 JSON + 预留字段建索引 |
| 7 | （稳定后）删除 shell.js extractGroup/extractAll 与 data-rank-timeline 解析 | DOM 契约退役 |

注意：V185 语义口径（分类整合=改名合并绝不合池重分组；信源"全部"删除不迁移）为用户锁定项，APP 迁移时不得回退。

## 十、冲突面评估

| 改动 | 新建 | 修改的上游文件 | 冲突风险 |
|---|---|---|---|
| 模型档案 | 0 | loader / filter / analyzer / translator / doctor（各 1-5 行） | 极小 |
| source_policy | core/source_policy.py | __main__.py、filter_pipeline.py（~20-30 行） | 小 |
| JSON 导出 | report/json_exporter.py | __main__.py、storage（各 1-2 行） | 极小 |
| 调度 | 0 | config.yaml、timeline.yaml custom 段 | 低 |

默认值全部不改变上游行为。避开 html.py / splitter.py / sqlite_mixin.py / analytics.py 四个大文件——仓库侧全部不碰（APP 退役 DOM 依赖后，html.py 何时改都不再影响 APP）。

## 十一、实施顺序与验证

| 步 | 内容 | 验证 |
|---|---|---|
| 1 | 模型档案 + roles | --doctor 逐档案连通；日志确认筛选/分析各走各的 model |
| 2 | source_policy | pinned 源只在独立展示 tab；analysis:false 源不进分析 |
| 3 | JSON 导出 | python -m json.tool 校验 index.json；逐字段核对与 APP extractAll 产物 1:1 |
| 4 | 调度 | --show-schedule 确认三个 period；日志确认每天 3 次分析、0 推送 |
| 5 | APP 端 data-client | APP 切 JSON 通道，四 tab + 历史回看回归 |
| 6 | 文档注释 | config.yaml 新键补中文注释 |

每步之后跑 python -m unittest discover tests，不破坏上游再进入下一步。

## 十二、决策记录（已与需求方确认）

1. source_policy 采用集中式（按源 ID 索引），不改每个源条目。
2. display 保留 main/pinned/both/hidden 四值，先实际用看效果。
3. filter:false 的源仓库不做分析，深度分析交 APP 端——接受此边界。
4. 模型采用 ai.profiles + ai.roles 结构。
5. 独立源分析放 APP 端，仓库零代码。
6. AI 分析维持标题级输入，不抓正文。
7. 早/午/晚三次分析，全程不推送，只看 HTML + JSON。
8. 热榜/RSS tab 不整合（html.py 冲突风险不值），整合在 APP 层实现。
9. 部署在自己的服务器（cron/systemd 每小时触发，不用 GitHub Actions 定时）；试用逻辑与 deploy-editor 均无影响。
10. JSON 是 APP 唯一数据契约，DOM 抓取过渡后退役；历史镜像 json/<date>/<hh-mm>.json + history.json 清单。
11. 契约 v3：顶层 1:1 对齐 APP extractAll 的 DATA 模型（camelCase，组={name,count,items[]}，条目九字段+七预留字段），APP 端零映射零视图改动；组名稳定唯一（APP 用 sources[].name 做持久化 key）。
12. 两层信息架构：精选层 = TrendRadar 产出（热榜+RSS 为原料，筛选+分析后经 index.json 进 APP 看板/热榜 tab）；广度层 = APP 本地 RssDb 订阅（用户自选、原样拉取、信源 tab 承载）。两层独立、数据不混、无需同步；RSS 订阅已本地化（RssDb，R3-R6 与 index.json 解耦），仓库 JSON 保留 rss 区块仅供筛选/分析/洞察。未来可选联动：精选层条目带 sourceId，可做"一键订阅此源"跳转本地 RssDb（一期不做）。
13. V185 语义口径锁定：分类整合=热榜+RSS 改名合并，绝不合池重分组；信源"全部"删除不迁移。
14. APP 收敛为三 tab：看板（stats + aiBlocks 今日洞察卡片 + 新上榜）/ 热榜（分类整合 + 信源筛选，V185 形态）/ 信源（本地 RssDb 管理）。AI tab 撤销、内容并入看板——纯 APP 侧视图调整，JSON 契约不感知 tab 结构。
