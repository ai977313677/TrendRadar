# TrendRadar 定制化改造技术方案

> 版本：v1.0（2026-12-01）
> 前提：fork 自 sansan0/TrendRadar，保持小改动、可持续合并上游。
> 总原则：**展示归展示、AI 归 AI，逐源控制；仓库只出数据，深度分析交给 APP。**

---

## 一、背景与目标

上游 TrendRadar 是"标题级热点趋势聚合"：采集热榜 + RSS → 关键词/AI 筛选 → AI 分析（仅基于标题元数据，不读正文）→ HTML 报告 + 推送。

定制目标：

1. **按环节选模型**：AI 筛选用便宜模型，AI 分析用好模型，支持多厂商（不同 api_key / api_base）。
2. **逐源参与控制**：每个信息源可独立配置是否参与展示、筛选、分析（如"置顶展示但不参与推荐"）。
3. **静态 JSON 接口源**：输出 `index.json` 供自研 APP 消费，作为信息整理的数据接口。
4. **调度**：每天早/午/晚三次 AI 分析，其余时间只采集+筛选+出报告，全程不推送。

不在仓库做的：对单个源的独立深度分析（APP 端手动触发，用 APP 内配置的模型）。

---

## 二、分支模型（保持上游可合并）

```bash
git remote add upstream https://github.com/sansan0/TrendRadar.git
git fetch upstream

# master 永远只做上游镜像，快进合并，不放业务改动
git switch master
git merge --ff-only upstream/master

# 长期定制分支
git switch -c custom
```

- GitHub 仓库默认分支设为 `custom`（仅影响仓库首页展示的代码视图；部署在自己的服务器上，不依赖 GitHub Actions schedule，此设置纯为方便查看）。
- 同步上游：`fetch upstream` → master `--ff-only` 合并 → custom `merge master`。
- 开启 `git config rerere.enabled true`，重复冲突只解一次。
- 每次同步后检查：`git diff upstream/master -- config/`（上游是否新增配置键），跑 `uv sync --frozen`、`python -m trendradar --doctor`、`python -m unittest discover tests`。

---

## 三、改造 1：模型档案与角色绑定（ai.profiles + ai.roles）

### 3.1 配置设计（config/config.yaml）

```yaml
ai:
  # 旧字段继续有效，作为未指定角色时的兜底默认
  model: "deepseek/deepseek-v4-flash"
  api_key: ""
  api_base: ""

  # 多厂商/多模型档案
  profiles:
    cheap:
      model: "deepseek/deepseek-v4-flash"
      api_key_env: "DEEPSEEK_API_KEY"     # 支持从环境变量取 key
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

  # 环节绑定档案
  roles:
    filter: "cheap"        # AI 筛选
    analysis: "strong"     # AI 分析
    translation: "cheap"   # AI 翻译
```

### 3.2 解析规则

1. `roles.<role>` 指向 `profiles` 中的档案 → 用档案覆盖生成该环节的 AI 配置。
2. `roles` 未写该环节 / 档案名不存在 → 回退 `ai.model` 等旧字段（即上游行为），档案名不存在时打印警告。
3. `api_key` 字面量优先，其次 `api_key_env` 环境变量，最后回退全局 `ai.api_key` / `AI_API_KEY`。
4. 档案可覆盖：`model / api_key / api_key_env / api_base / temperature / max_tokens / timeout / num_retries / fallback_models / extra_params`；未覆盖的键沿用全局 `ai` 段。

### 3.3 代码落点

| 文件 | 改动 |
|---|---|
| [trendradar/core/loader.py](file:///workspace/trendradar/core/loader.py) `_load_ai_config`（L370 附近） | 增加 `PROFILES`、`ROLES` 两个键的加载 |
| 新增 `resolve_ai_config(ai_config, role)`（放 loader.py 或独立小模块） | 按角色合并：全局 ai 段 + 档案覆盖，返回 AIClient 可消费的 dict |
| [trendradar/ai/filter.py](file:///workspace/trendradar/ai/filter.py) L46、[trendradar/ai/analyzer.py](file:///workspace/trendradar/ai/analyzer.py) L107、[trendradar/ai/translator.py](file:///workspace/trendradar/ai/translator.py) L57 | 三处 `AIClient(ai_config)` 前按各自角色 resolve |
| [trendradar/commands/doctor.py](file:///workspace/trendradar/commands/doctor.py) L148 | `--doctor` 增加逐档案连通性校验 |

`AIClient` 本身不动（构造时传不同 MODEL/API_KEY/API_BASE 已支持）。

---

## 四、改造 2：source_policy 逐源参与控制

### 4.1 配置设计（config/config.yaml，集中式，按源 ID 索引）

```yaml
source_policy:
  platforms:
    toutiao:
      display: pinned        # 展示环节：main | pinned | both | hidden
      filter: false          # 是否参与 AI/关键词筛选
      analysis: false        # 筛选命中内容是否进入 AI 分析
    weibo:
      display: main
      filter: true
      analysis: true
    cls-hot:
      display: main
      filter: true
      analysis: false        # 展示 + 筛选，但不进 AI 分析
  rss:
    hacker-news:
      display: main
      filter: true
      analysis: true
    ruanyifeng:
      display: pinned
      filter: false
      analysis: false
```

### 4.2 字段语义

| 字段 | 取值 | 行为 |
|---|---|---|
| `display` | `main` | 只进主区（"热榜/RSS" tab），筛选命中才显示 |
| | `pinned` | 只进"独立展示" tab（整榜原样展示），主区不再出现 |
| | `both` | 两边都出现（= 上游现状） |
| | `hidden` | 报告不展示，数据照常采集，仍可参与筛选/分析 |
| `filter` | bool | false = 该源不进 AI 筛选与关键词筛选 |
| `analysis` | bool | false = 该源筛选命中的条目不进 AI 分析 |

数据流：**采集永远全量** → 筛选（filter）→ 分析（analysis）→ 展示（display）。

典型组合：

| 场景 | display | filter | analysis |
|---|---|---|---|
| 普通源 | main | true | true |
| 置顶但不推荐（今日头条式） | pinned | false | false |
| 置顶 + 参与筛选分析（主区不重复） | pinned | true | true |
| 展示但不进分析 | main | true | false |
| 纯信号源（报告看不见，但参与筛选分析） | hidden | true | true |

### 4.3 优先级与兼容规则

1. `source_policy` 配置过的源以其为准；未配置的源保持上游默认行为（display=both 效果，参与筛选与分析）。
2. 上游 `display.standalone` 保留兼容：源同时出现在 standalone 和 source_policy 时，**policy 优先**。
3. `platforms.sources[].enabled` / `rss.feeds[].enabled` 仍是采集总开关，policy 不影响采集。
4. 边界：`filter:false` 的源不进仓库 AI 分析（仓库分析只消费筛选结果）；其深度分析由 APP 端用 JSON 数据自行完成。

### 4.4 代码落点

| 文件 | 改动 |
|---|---|
| 新增 `trendradar/core/source_policy.py`（约 80 行） | 加载 + 归一化 + 查询接口：`policy_for(platform_id/feed_id)`、`excluded_from_filter()`、`excluded_from_analysis()`、`display_of()` |
| [trendradar/__main__.py](file:///workspace/trendradar/__main__.py) | 进入流水线前按 policy 分流：pinned/hidden 源从筛选数据中移出；pinned 数据交给 standalone 渲染；hidden 直接丢弃展示 |
| [trendradar/ai/filter_pipeline.py](file:///workspace/trendradar/ai/filter_pipeline.py) `_collect_pending_news/_rss`（L276-303 附近） | 跳过 `filter:false` 的源（按 `source_id` / platform 判断，各约 5 行） |
| [trendradar/ai/analyzer.py](file:///workspace/trendradar/ai/analyzer.py) | 分析前剔除 `analysis:false` 的源（传入前过滤即可，函数本身不动） |

---

## 五、改造 3：静态 JSON 导出（APP 接口源）

### 5.1 配置

```yaml
storage:
  formats:
    json: true     # 新增：生成 index.json + 按天归档；默认 false，不影响上游
```

### 5.2 输出位置

```
output/
  index.json               ← 最新一份，APP 拉这个
  news/2026-12-01.json     ← 按天归档
```

输出：`output/index.json`（最新）+ `output/news/YYYY-MM-DD.json`（按天归档）。自部署场景下本地直接写盘，由自有静态服务（nginx 等）或 S3 暴露给 APP；无需改动任何 GitHub workflow。

### 5.3 字段契约（APP 消费）

```json
{
  "generated_at": "2026-12-01T08:33:00+08:00",
  "report_mode": "current",
  "metadata": {
    "hotlist_total": 120,
    "rss_total": 30,
    "search_total": 0,
    "curated_count": 18,
    "pinned_count": 25
  },
  "pinned": {
    "platforms": [
      {
        "id": "zhihu",
        "name": "知乎",
        "items": [
          {
            "title": "...", "url": "...", "rank": 1,
            "rank_timeline": [[7,30],[8,33]],
            "first_seen_at": "...", "last_seen_at": "...",
            "appear_count": 5
          }
        ]
      }
    ],
    "rss_feeds": [
      { "id": "hacker-news", "name": "Hacker News",
        "items": [{ "title": "", "url": "", "published_at": "", "author": "" }] }
    ]
  },
  "curated": {
    "tags": [
      {
        "tag": "AI/大模型",
        "priority": 1,
        "items": [
          {
            "title": "...", "url": "...",
            "source_id": "weibo", "source_name": "微博热搜",
            "source_type": "hotlist",
            "rank": 3, "rank_timeline": [[7,30],[8,33]],
            "relevance_score": 0.92,
            "first_seen_at": "...", "last_seen_at": "...",
            "appear_count": 5
          }
        ]
      }
    ]
  },
  "rss": [
    { "feed_id": "hacker-news", "feed_name": "HN", "title": "", "url": "", "published_at": "", "author": "" }
  ],
  "web_search": [
    { "query": "AI 芯片",
      "items": [{ "title": "", "url": "", "summary": "", "source_name": "", "authority": 3 }] }
  ],
  "ai_analysis": {
    "success": true,
    "core_trends": "...", "sentiment_controversy": "...",
    "signals": "...", "rss_insights": "...", "outlook_strategy": "...",
    "analyzed_news": 18
  }
}
```

设计要点：

- 每条 curated 条目带 `source_id / source_type` → APP 可按源过滤做独立分析。
- curated 按标签分组，热榜与 RSS 已在数据层混合；APP 做"统一信息流"只需忽略 `source_type`。
- pinned 区为整榜原样数据，APP 想分析钉选源直接取这里。
- `ai_analysis` 字段对齐 [AIAnalysisResult](file:///workspace/trendradar/ai/analyzer.py#L34-L66)。

### 5.4 代码落点

| 文件 | 改动 |
|---|---|
| 新增 `trendradar/report/json_exporter.py`（约 200 行） | 单向转换：流水线已有数据 → 上述 JSON，不反向解析 |
| `StorageManager`（storage 模块） | 新增 `save_json_report(local_path, remote_path)`，复用 save_html_report 模式（本地写 + 可选 S3 上传） |
| [trendradar/__main__.py](file:///workspace/trendradar/__main__.py) | HTML 生成后追加一行调用 |

---

## 六、改造 4：调度与部署形态（自部署，纯 YAML + 服务器 cron）

部署形态：**运行在自己的服务器上**（cron / systemd timer 每小时触发 `python -m trendradar`），不使用 GitHub Actions 定时。仓库内的 `crawler.yml` 保持原样或直接不启用 Actions 即可——试用期逻辑只存在于该 workflow 内，程序本体无任何限制。

config.yaml：

```yaml
schedule:
  enabled: true
  preset: "custom"
```

timeline.yaml 的 custom 段：

```yaml
custom:
  default:
    collect: true            # 每小时采集
    analyze: false           # 默认只采集+筛选+出报告
    ai_mode: "current"
    push: false              # 全程不推送
    report_mode: "current"
    once: { analyze: false, push: false }

  periods:
    morning:
      name: "早间分析"
      start: "07:00"
      end: "09:00"
      analyze: true
      ai_mode: "current"
      report_mode: "current"
      once: { analyze: true, push: false }
    noon:
      name: "午间分析"
      start: "12:00"
      end: "14:00"
      analyze: true
      ai_mode: "current"
      report_mode: "current"
      once: { analyze: true, push: false }
    evening:
      name: "晚间汇总"
      start: "18:00"
      end: "21:00"
      analyze: true
      ai_mode: "daily"
      report_mode: "daily"
      once: { analyze: true, push: false }

  day_plans:
    all_day: { periods: ["morning", "noon", "evening"] }
  week_map: { 1: all_day, 2: all_day, 3: all_day, 4: all_day, 5: all_day, 6: all_day, 7: all_day }
```

效果：每小时采集 → AI 筛选（便宜模型）→ index.html + index.json；早/午/晚窗口各多跑一次 AI 分析（好模型，`once.analyze` 去重保证每天恰好 3 次）；推送全程关闭。

---

## 七、APP 端职责（仓库不做）

```
拉取 index.json
  → 用户选源（source_id / feed_id）
  → 过滤该源条目（curated + pinned 都可取）
  → 标题列表 + APP 自有提示词 → 调 APP 内配置的 LLM
  → 展示深度分析结果
```

- 正文抓取、联网补充都由 APP 自行实现（仓库 AI 分析本就只用标题，正文能力不依赖仓库）。
- 仓库 MCP Server 不需要为此改造或部署。

---

## 八、冲突面评估

| 改动 | 新建文件 | 修改的上游文件 | 规模 | 冲突风险 |
|---|---|---|---|---|
| 模型档案 | 0 | loader.py、filter.py、analyzer.py、translator.py、doctor.py | 每处 1-5 行 | 极小 |
| source_policy | core/source_policy.py | __main__.py、filter_pipeline.py | 新 ~80 行 + 上游 ~20-30 行 | 小 |
| JSON 导出 | report/json_exporter.py | __main__.py、storage 一处 | 新 ~200 行 + 各 1-2 行 | 极小 |
| 调度 | 0 | config.yaml、timeline.yaml（custom 段） | 纯配置 | 低 |

所有新开关默认值不改变上游行为：`roles` 未配置回退 `ai.model`；`source_policy` 未配置=上游默认；`storage.formats.json` 默认 false。

需避开的上游高频大文件：report/html.py（~6800 行）、notification/splitter.py（~2400 行）、storage/sqlite_mixin.py（~2200 行）、mcp_server/tools/analytics.py（~2600 行）——本方案全部不碰。

---

## 九、上游机制处理（自部署形态）

1. **7 天试用/签到逻辑：不影响**。该逻辑 100% 位于 [crawler.yml](file:///workspace/.github/workflows/crawler.yml#L62-L94) workflow 内（`gh api` 查历史 + `gh workflow disable`），Python 程序本体零试用期代码（已 grep 验证）。自部署不跑该 workflow，永远不会被禁用。GitHub 侧直接不启用 Actions（或保持 workflow 原样不管它）。
2. **deploy-editor.yml：不需要，忽略或删除**，零影响。
3. `version` 文件不改动（版本检查指向上游，作为"上游有新版"的信号）。

---

## 十、实施顺序与验证

| 步 | 内容 | 验证 |
|---|---|---|
| 1 | 模型档案 + roles | `--doctor` 逐档案连通；日志确认筛选/分析各走各的 model |
| 2 | source_policy | 配一个 pinned 源：只出现在独立展示 tab，筛选结果无它，分析无它；配一个 analysis:false 源验证分析剔除 |
| 3 | JSON 导出 | 完整跑一轮，`python -m json.tool` 校验 index.json；核对字段契约 |
| 4 | 调度 | `--show-schedule` 确认三个 period；观察一天日志确认每天恰好 3 次分析、0 推送 |
| 5 | 文档与注释 | config.yaml 新键补中文注释 |

每步之后跑 `python -m unittest discover tests`，不破坏上游再进入下一步。

---

## 十一、决策记录（已与需求方确认）

1. source_policy 采用**集中式**（按源 ID 索引），不改每个源条目。
2. display 保留 `main / pinned / both / hidden` 四值，先实际用看效果。
3. `filter:false` 的源仓库不做分析，深度分析交 APP 端——接受此边界。
4. 模型采用 `ai.profiles + ai.roles` 结构。
5. 独立源分析放 APP 端，仓库零代码。
6. AI 分析维持标题级输入，不抓正文。
7. 早/午/晚三次分析，全程不推送，只看 HTML + JSON。
8. 热榜/RSS tab 不整合（html.py 冲突风险不值），整合在 APP 层实现（curated 已按标签混排，条目带 source_type）。
9. **部署在自己的服务器**（cron/systemd 每小时触发，不用 GitHub Actions 定时）。试用/签到逻辑仅存在于 crawler.yml workflow 内，自部署零影响；deploy-editor.yml 不需要，忽略或删除。
