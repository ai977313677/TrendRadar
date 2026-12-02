# TrendRadar 定制化改造技术设计

> 版本：v3.3（2026-12-02）——基于仓库代码逐点核实后的详细设计，含精确锚点、函数签名、伪代码、测试门禁。v3.1 新增设计五（G5 双层摘要）、模型选型（8.4）、峰谷对齐（7.3）、token 估算（8.5）；v3.2 历史 JSON 天级化、摘要进契约；v3.3 按批注：截断全文不持久化（APP 不消费截断文本）、新增 7.4 AI 分析变更趋势 diff。
> 范围：TrendRadar 仓库四项改造 + APP（trendradar-mobile-app）协同契约。
> 原则：最小侵入、默认不改变上游行为、避开上游高频改动文件（html.py / splitter.py / sqlite_mixin.py / analytics.py）、可持续合并上游。

---

## 1. 目标与非目标

**目标**

| # | 目标 | 一句话设计 |
|---|---|---|
| G1 | 按环节选模型 | 筛选/分析/翻译三个角色各自绑定一个"模型档案"，支持多厂商 |
| G2 | 逐源参与控制 | 每个源独立配置 展示区/是否筛选/是否分析（source_policy） |
| G3 | 静态 JSON 接口 | 每次运行输出 index.json + 历史快照，作为 APP 唯一数据契约 |
| G4 | 三时段调度 | 早/午/晚各一次 AI 分析，其余小时只采集+筛选+出报告，全程不推送 |

**非目标**

- 单源深度分析（APP 端用 APP 内模型做，仓库零代码）
- 抓正文、改 AI 分析输入粒度（维持标题级）
- 改动 HTML 报告的展示结构（html.py 不碰）
- 任何 GitHub Actions 相关改造（自部署，workflow 不跑）

---

## 2. 代码事实基线（已逐点核实，设计以此为据）

| 事实 | 位置 | 设计依据 |
|---|---|---|
| AI 配置加载：`_load_ai_config` 读 `config_data["ai"]`，返回**大写键**字典 `MODEL/API_KEY/API_BASE/TIMEOUT/TEMPERATURE/MAX_TOKENS/NUM_RETRIES/FALLBACK_MODELS/EXTRA_PARAMS` | trendradar/core/loader.py L370-391 | G1 在此扩展 PROFILES/ROLES |
| AppContext 持有合并配置大字典，AI 用 `config.get("AI", {})` | core/loader.py L646-706、context.py L69-77 | 角色解析后仍以同形状注入 |
| `AIClient.__init__(config)` 读大写键；`chat()` 中 `"model"` 固定取构造时的 `self.model`，**无 per-call 覆盖** | ai/client.py L18、L72、L99-101 | G1 必须在**构造前**解析角色，不能靠调用时传参 |
| 筛选：`AIFilter.__init__(ai_config, filter_config, get_time_func, debug)`，构造 AIClient 于 L46；入口 `classify_batch(titles, tags, interests_content)`，titles=`[{id,title,source}]`，返回 `[{news_item_id, tag_id, relevance_score}]` | ai/filter.py L39-46、L310 | G1 改构造处的 ai_config 来源 |
| 筛选编排：`AIFilterPipeline.run(interests_file)`；待筛集合来自 `storage.get_all_news_ids()`，热榜条目 `{id,title,source_id,source_name}`，RSS 另含 `published_at` 且先过新鲜度过滤（`_feed_max_age_map`/`is_within_days`） | ai/filter_pipeline.py L23-31、L276-303 | G2 的 filter 排除钩子落点 |
| 分析：构造 AIClient 于 L107；`analyze(stats, rss_stats, report_mode, report_type, platforms, keywords, standalone_data, search_stats)`；stats=`List[Dict]`，每项含 `titles` 列表，title 条目含 `source_name/ranks/first_time/last_time/count/rank_timeline`；`AIAnalysisResult` 含 `core_trends/sentiment_controversy/signals/rss_insights/search_insights/outlook_strategy/success/...` | ai/analyzer.py L34-66、L107、L131-141、L334-363 | G1 改构造处；G2 的 analysis 排除在 stats 进入前做；G3 的 aiBlocks 直接取文本字段 |
| 翻译：`AITranslator.__init__(translation_config, ai_config)`，构造 AIClient 于 L57 | ai/translator.py L40、L57 | G1 改构造处 |
| 主流水线：`run()` 顺序 = scheduler.resolve() → _crawl_data → _crawl_rss_data → _crawl_web_search_data → _execute_mode_strategy | __main__.py L1949-2001 | 四项改造的时序锚点 |
| 分析入口：`_run_ai_analysis(stats, rss_items, mode, report_type, id_to_name, current_results, schedule, standalone_data, search_items)`；`schedule.analyze` 拦截于 L329，once 去重于 L333-340 | __main__.py L311-340 | G4 已有去重机制，复用 |
| HTML 生成于 `_run_analysis_pipeline` 内 `ctx.generate_html(...)`（含落盘+save_html_report） | __main__.py L786-823 | G3 的调用点（HTML 之后一行） |
| 推送：`_send_notification_if_needed` | __main__.py L827 | G4 全关即可，无代码 |
| 存储：`StorageManager(backend_type, data_dir="output", enable_txt, enable_html, remote_config, ...)`；`save_html_report(html, filename)` 委托 backend；local 写 `output/html/{date}/{filename}`，remote 传 S3（键 `REMOTE.BUCKET_NAME/ACCESS_KEY_ID/...`，env 兼容 `S3_*`） | trendradar/storage/manager.py L30-42、L266-268、L111-114；storage/local.py L392；storage/remote.py L686；context.py L201-218 | G3 照此模式加 `save_json_report` |
| 数据模型：`NewsItem{title, source_id, source_name, rank, url, mobile_url, crawl_time, ranks[], first_time, last_time, count, rank_timeline}`；`RSSItem{title, feed_id, feed_name, url, guid, published_at, summary, author, crawl_time, first_time, last_time, count}`。**无 platform_id 字段，热榜源标识就是 source_id** | trendradar/storage/base.py L13-32、L70-87 | G2/G3 的源标识与字段映射 |
| "新上榜"：`_detect_new_titles_impl` 只认历史从未出现过的标题，返回 `{source_id: {title: NewsItem}}`；RSS 新增 `detect_new_rss_items` | trendradar/storage/sqlite_mixin.py L627-649；__main__.py L1189/1209 | G3 的 news[] 数据源 |
| 平台配置：config.yaml `platforms.sources[- id, name, enabled, expected_domain]`，loader 过滤后入 `config["PLATFORMS"]`；RSS 在 `rss.feeds`；关键词在 config/frequency_words.txt；**无逐源配置区**（本设计新增 source_policy 与之平行） | config/config.yaml L70+、L129；core/loader.py L695-696 | G2 配置锚点 |
| 调度：`ResolvedSchedule{report_mode, ai_mode, once_analyze, once_push, ...}`；custom 段原样 deepcopy（`_build_timeline`）；`once.analyze` 语义 = 窗口内首次才执行，去重记录走 storage `has_period_executed`；`ai_mode: follow_report` 跟随 report_mode | trendradar/core/scheduler.py L18-34、L87-105、L107-180（once 在 L174）、L291-296、L298-325 | G4 零代码，纯配置 |
| HTML region 注入：循环 region_order 注 `data-region`，new_items 拆 3 子块；standalone 渲染入口 `render_standalone_html` | trendradar/report/html.py L4768-4790、L4241 | G3 数据来源对照（不改 html.py） |
| doctor：`AIClient(config["AI"]).validate_config()`，**仅配置校验，不发网络请求** | trendradar/commands/doctor.py L145-157 | G1 扩展为逐档案校验（修正：不是连通性探测） |
| 测试：9 个 unittest 文件，`python -m unittest discover -s tests`；无 loader/filter 直接单测 | tests/ | G1-G3 各补 1 个单测文件 |

**对 v2.x 方案的两处修正**

1. ~~"AIClient 已支持 per-call model 覆盖"~~ → 不支持，`model` 恒取构造值。角色解析必须在构造前完成（本设计第 4 章即是如此，方案行为不变，论据修正）。
2. ~~"--doctor 做连通性校验"~~ → 现状只做 `validate_config()`。G1 的验证扩展为逐档案配置校验 + 可选 `--doctor --ping-ai` 发一次最小请求。

---

## 3. 总体架构

```
                    config.yaml
                        │ loader
                        ▼
              ┌─────────────────────┐
              │  core/loader.py     │  AI 段新增 PROFILES/ROLES 解析
              │  core/source_policy │  新模块：逐源参与策略（新文件）
              └─────────┬───────────┘
                        ▼
  run() 每小时触发（cron/systemd）──────────────────────────────
  │ 1 采集（永远全量，policy 不影响采集）                         │
  │ 2 筛选  filter_pipeline ── 跳过 policy.filter=false 的源     │
  │ 3 分析  _run_ai_analysis ── 剔除 policy.analysis=false 源    │
  │        （窗口内 once.analyze 才执行，模型=roles.analysis）     │
  │ 4 报告  ctx.generate_html（HTML 不变）                        │
  │ 5 导出  json_exporter（新）→ index.json + json/history.json  │
  │         + json/<date>/<hh-mm>.json                           │
  │ 6 存储  save_html_report + save_json_report（同 backend）     │
  ▼ 7 推送：schedule.push=false 全程关闭
  HTML（浏览器用户）   JSON（APP 唯一数据契约）   S3（可选同传）
```

**模块新增/修改总览**

| 模块 | 类型 | 规模 | 上游冲突面 |
|---|---|---|---|
| `trendradar/core/source_policy.py` | 新建 | ~90 行 | 零 |
| `trendradar/report/json_exporter.py` | 新建 | ~260 行 | 零 |
| `trendradar/core/loader.py` | 修改 | +35 行（`_load_ai_config` 扩展） | 极低（函数内追加） |
| `trendradar/ai/{filter,analyzer,translator}.py` | 修改 | 各 1-3 行（构造参数换源） | 极低 |
| `trendradar/ai/filter_pipeline.py` | 修改 | +6 行（两处排除） | 低 |
| `trendradar/__main__.py` | 修改 | +15 行（分流 + 导出调用） | 低 |
| `trendradar/commands/doctor.py` | 修改 | +12 行（逐档案校验） | 低 |
| `trendradar/core/context.py` | 修改 | +4 行（policy 加载进 ctx） | 低 |
| `config/config.yaml`、`config/timeline.yaml` | 配置 | 新增键 | 中（上游也改配置，冲突可手工解） |
| `tests/test_ai_profiles.py` 等 | 新建 | 3 个文件 | 零 |

---

## 4. 设计一：模型档案与角色绑定（G1）

### 4.1 配置 schema（config/config.yaml 的 ai 段）

```yaml
ai:
  # ── 旧字段：全局兜底（上游语义不变）──
  model: "deepseek/deepseek-v4-flash"
  api_key: ""                      # 字面量或留空走 env
  api_base: ""
  # ── 新增：档案池（选型依据见 8.4 节，2026-12 实价）──
  profiles:
    cheap:
      model: "deepseek/deepseek-flash"    # 闲时 ~¥1/M，前缀缓存命中 ¥0.04 级
      api_key_env: "DEEPSEEK_API_KEY"     # 支持从环境变量取 key
      temperature: 0.7
      max_tokens: 2000
    strong:
      model: "deepseek/deepseek-v4-pro"   # 闲时 ~¥4.75/M，1024k 上下文
      api_key_env: "DEEPSEEK_API_KEY"     # 与 cheap 共用同一 key 亦可
      max_tokens: 8000
    local:                                 # 可选：本机 ollama，enrich 用则零成本
      model: "ollama_chat/qwen3:8b"
      api_base: "http://localhost:11434"
  # ── 新增：角色绑定 ──
  roles:
    filter: "cheap"        # AI 筛选
    enrich: "cheap"        # G5 正文摘要 map（可换 local 零成本）
    analysis: "strong"     # AI 分析（reduce）
    translation: "cheap"   # AI 翻译
```

**可覆盖键**：`model / api_key / api_key_env / api_base / temperature / max_tokens / timeout / num_retries / fallback_models / extra_params`。档案未写的键沿用全局 `ai` 段。

### 4.2 解析算法（新增纯函数，放 core/loader.py）

```python
def _resolve_ai_config(ai_config: dict, role: str | None) -> dict:
    """按角色解析出一份大写键 AI 配置（AIClient 可直接消费）。
    规则：
    1. role 为空 或 roles 里未绑定 或 profiles 缺该档案 → 返回全局兜底 dict（现状行为），
       仅在 role 显式指定但解析失败时 logger.warning 一次；
    2. 合并顺序：全局 ai 段(旧字段) → 档案覆盖；api_key 优先级：
       档案 api_key 字面量 > 档案 api_key_env 环境变量 > 全局 api_key > 全局 env 兼容(AI_API_KEY)；
    3. 输出与大写键形状一致：MODEL/API_KEY/API_BASE/TIMEOUT/TEMPERATURE/
       MAX_TOKENS/NUM_RETRIES/FALLBACK_MODELS/EXTRA_PARAMS。
    """
```

实现要点：
- `_load_ai_config`（loader.py L370-391）改造为内部先读 `PROFILES = ai_config.get("profiles", {})`、`ROLES = ai_config.get("roles", {})` 存进返回 dict 的旁路键 `_PROFILES/_ROLES`（下划线开头，AIClient 不读，无侵入）；
- 各构造点调用 `_resolve_ai_config(config["AI"], role)` 后再传给 AIClient——**AIClient 零改动**；
- 四个角色常量集中在 loader：`AI_ROLE_FILTER/AI_ROLE_ENRICH/AI_ROLE_ANALYSIS/AI_ROLE_TRANSLATION`（enrich 为 G5 摘要角色，见第 8 章）。

### 4.3 三处构造点改法（各 1-3 行）

| 位置 | 现状 | 改为 |
|---|---|---|
| ai/filter.py L46 | `self.client = AIClient(ai_config)` | 上游构造处由 `AIFilterPipeline` 传入的 `ai_config` 换成已解析的（在 filter_pipeline 构造 AIFilter 前调用 `_resolve_ai_config(ai_config, "filter")`，filter.py 本身不动） |
| ai/analyzer.py L107 | `self.client = AIClient(ai_config)` | 调用方 `__main__._run_ai_analysis` 构造 analyzer 前 `ai_config = _resolve_ai_config(ai_config, "analysis")`（analyzer.py 不动） |
| ai/translator.py L57 | `self.client = AIClient(ai_config)` | `AITranslator.__init__` 首行 `ai_config = _resolve_ai_config(ai_config, "translation")`（1 行） |

> 设计取舍：解析放在**调用方**而不是 AIClient 内部，保证 AIClient 与上游逐字节一致，合并冲突面最小。

### 4.4 doctor 扩展（commands/doctor.py L145 附近）

- 现有校验保持；新增循环：对 `roles` 里引用到的每个档案构造 resolved 配置，逐个跑 `validate_config()`，输出 `✓ cheap(deepseek/...)  ✓ strong(openai/gpt-4o)  ⚠ local(api_base 不可达校验跳过)`；
- 可选开关 `--doctor --ping-ai`：对每个档案发一次 `max_tokens=1` 的最小请求，报告延迟（自部署排查多厂商 key 用，默认不开）。

### 4.5 边界与测试

| 边界 | 行为 |
|---|---|
| roles 未配置 | 三角色全走全局兜底 = 上游行为 |
| roles 指向不存在的档案 | warning + 回退全局；doctor 标 ⚠ |
| api_key_env 变量缺失 | warning + 回退全局 api_key；两者都空且该角色会被用到 → doctor fail |
| FALLBACK_MODELS | 档案可覆盖；解析后 AIClient 行为不变 |

**单测**（tests/test_ai_profiles.py）：解析正确性（覆盖/回退/env 优先级/异常档案告警）约 6 个用例；复用 test_ai_extra_params.py 的构造断言风格。

---

## 5. 设计二：source_policy 逐源参与控制（G2）

### 5.1 配置 schema（config/config.yaml 新增顶层段）

```yaml
source_policy:
  platforms:                # key = crawler 平台 id（= NewsItem.source_id）
    toutiao: { display: pinned, filter: false, analysis: false }
    weibo:   { display: main,   filter: true,  analysis: true  }
    cls-hot: { display: main,   filter: true,  analysis: false }
  rss:                      # key = rss.feeds 里的 feed id（= RSSItem.feed_id）
    hacker-news: { display: main,   filter: true,  analysis: true }
    ruanyifeng:  { display: pinned, filter: false, analysis: false }
```

### 5.2 语义矩阵

| 字段 | 值 | 采集 | 筛选 | 分析 | 主区 | 独立展示区 | index.json |
|---|---|---|---|---|---|---|---|
| display | main | ✔ | 按 filter | 按 analysis | ✔（命中才出现） | ✘ | curated 区 |
| | pinned | ✔ | 按 filter* | 按 analysis* | ✘ | ✔ 整榜 | sources 区 |
| | both | ✔ | 按 filter | 按 analysis | ✔ | ✔ | curated + sources |
| | hidden | ✔ | 按 filter | 按 analysis | ✘ | ✘ | ✘（条目不出现） |
| filter | false | ✔ | **跳过** | —（不命中则无从分析） | — | — | — |
| analysis | false | ✔ | — | **剔除**（即使命中） | — | — | — |

\* pinned+filter:true 的组合合法（置顶展示且参与筛选，上游"独立展示"默认行为即近似此态）；pinned+analysis:true 时其筛选命中条目进分析，与上游一致。

**兼容规则**

1. 未配置的源 = 上游默认行为（参与筛选/分析；展示遵循现有 display.standalone 逻辑）；
2. `display.standalone`（上游已有配置）与 policy 冲突时 **policy 优先**，启动时 logger.info 提示一次；
3. `platforms.sources[].enabled=false` 仍是采集总开关，优先级最高，policy 不复活被禁源。

### 5.3 新模块 core/source_policy.py（~90 行）

```python
class SourcePolicy:
    """只读查询对象，ctx 加载一次，全程只查不改。"""
    def __init__(self, raw: dict): ...
    def display_of(self, kind: str, source_id: str) -> str:   # 'main'|'pinned'|'both'|'hidden'|默认
    def in_filter(self, kind: str, source_id: str) -> bool     # 默认 True
    def in_analysis(self, kind: str, source_id: str) -> bool   # 默认 True
    def pinned_ids(self, kind: str) -> set[str]
    def is_configured(self) -> bool                            # 便于全链路短路
```

- key 归一化：strip + 小写比对（crawler 平台 id 历史上大小写不敏感）；
- 未知 kind 抛 ValueError（内部代码约定，不来自用户输入）。

### 5.4 改动点

**(a) ai/filter_pipeline.py 两处排除（各 ~3 行）**

`_collect_pending_news`（L276-303）：遍历候选时

```python
if not self.ctx.source_policy.in_filter("platform", item["source_id"]):
    continue
```

`_collect_pending_rss`：同型判断，kind 用 `"rss"`、id 取 `feed_id`。
> 放在"待筛集合收集"层而不是 classify_batch 内，关键词筛选路径（非 AI 模式）同样生效——检查关键词筛选数据入口若不经 pipeline，则在 `__main__` 的关键词筛选取数处补同型过滤（实施时确认，见 §10 步骤 2 验证项）。

**(b) __main__.py 分析前剔除（+8 行）**

`_run_ai_analysis` 内，stats 构造完成后：

```python
policy = self.ctx.source_policy
for block in stats:
    block["titles"] = [t for t in block["titles"]
                       if policy.in_analysis("platform", t["source_id"])]
# rss_stats 同型；standalone_data 不变（置顶源摘要本来就不依赖 analysis 开关）
```

**(c) __main__.py 展示分流（+7 行）**

`ctx.generate_html` 调用前：`data_source` 按源拆列——
`pinned_ids ∪ (display==pinned)` 的源条目从主区数据中移除（若其已由上游 standalone 机制渲染则不重复移除）；`display==hidden` 的源条目从主区与 standalone 输入中均移除。
> html.py 不动：分流发生在传入 `generate_html` 的数据层。

**(d) context.py（+4 行）**：`AppContext.__init__` 读 `config["SOURCE_POLICY"]`（loader 已放入）构造 `self.source_policy = SourcePolicy(...)`。

### 5.5 测试

- tests/test_source_policy.py：矩阵全组合 8 例 + 大小写归一 1 例 + standalone 冲突提示 1 例；
- 集成验证（手动）：配置 toutiao 为 pinned+filter:false → 跑一次 → 断言：独立展示区含头条整榜；AI 筛选日志无头条条目；分析 prompt 无头条标题；index.json sources[] 含头条、curated 不含。

---

## 6. 设计三：JSON 导出（G3，契约 v3）

### 6.1 输出物与路径

| 文件 | 写入时机 | 内容 |
|---|---|---|
| `{data_dir}/index.json` | 每次运行 | 最新快照（APP 实时态；条目含 summary 字段，**不含全文**） |
| `{data_dir}/json/days.json` | 每次运行覆盖 | 天级索引 `[{date, newsCount, rssCount, aiRuns}]`，APP 历史回看入口 |
| `{data_dir}/json/days/{YYYY-MM-DD}.json` | 每次运行重写（当天覆盖） | **当天聚合视图**：union 库中当天全部条目 + 当天全部 aiBlocks（含 7.4 diff 区块）+ 各轮 `{time,total,matched}` 计数曲线 |

- 天级语义（按批注定稿）：**小时/半小时级快照取消**（`<date>/<HH-MM>.json` 镜像与 history.json 的 runs 追加均不做）。当天文件 = 当天聚合：条目取库中当天 union（任何时刻上榜过的条目都在，含 firstSeenAt），AI 区保留当天三次分析全部结果；每轮运行从库重聚合后覆盖写，无内存累积
- 开启开关：`storage.formats.json: true`（默认 false → 不写任何 JSON，上游零感知）。remote backend 开启时三件随 S3 同传（复用 remote.py 上传通道）
- 体积量级：单天 union 数百条目（含 80~120 字摘要）≈ 100~200KB，可接受；index.json 不携带全文（实时态保持轻量）

### 6.2 契约 v3（与 APP `extractAll()` 的 DATA 产物 1:1）

```jsonc
{
  "generatedAt": "12-01 08:33",            // APP 展示格式
  "generatedAtIso": "2026-12-01T08:33:00+08:00",
  "reportMode": "current",
  "stats": [ { "label": "热榜总量", "value": "120" } ],
  "news":   [ { "name": "微博热搜", "count": 3, "items": [ /* item */ ] } ],
  "hotlist": [ { "name": "AI", "count": 6, "items": [ /* item */ ] } ],
  "rss":    [ { "name": "Hacker News", "count": 10, "items": [ /* item */ ] } ],
  "sources": [ { "name": "知乎", "count": 20, "items": [ /* item */ ] } ],
  "aiBlocks": [
    { "title": "核心趋势", "content": "纯文本" },
    { "title": "情绪与争议", "content": "纯文本" },
    { "title": "关键信号", "content": "纯文本" },
    { "title": "RSS 洞察", "content": "纯文本" },
    { "title": "搜索洞察", "content": "纯文本" },   // 仅 web_search 启用时存在
    { "title": "展望与策略", "content": "纯文本" }
  ]
}
```

**组结构** `{name, count, items[]}`；**条目结构**（九个 APP 消费字段 + 八个预留字段，全部 camelCase）：

| APP 九字段 | 来源（真实字段名） | 说明 |
|---|---|---|
| title | NewsItem.title / RSSItem.title | |
| url | NewsItem.url / RSSItem.url | |
| source | source_name / feed_name | 组名 key 必须稳定唯一（APP 用 sources[].name 做持久化筛选 key） |
| rank | NewsItem.rank / RSS 恒 null | |
| trend | rank_timeline 末两差值（同 html.py 展示口径），无变化为 null | `[+2]` 型（实施时以 html.py 实际渲染算法为准对齐） |
| time | last_time → `HH:MM` | |
| count | count | |
| rankTimeline | rank_timeline（`[[hh,mm],...]` 原格式） | RSS 恒 null |
| rankSource | source_id / feed_id | |

| 预留字段（APP 暂不消费） | 来源 | 用途 |
|---|---|---|
| sourceId / sourceType | source_id+kind（platform/rss） | APP 独立源分析过滤 |
| isNew | 新上榜检测结果 | 替代 new_items DOM 区 |
| relevanceScore | AI 筛选返回的 relevance_score | 排序/深挖参考；关键词模式为 null |
| summary | G5 摘要缓存（article_contents.summary） | 条目直接携带 80~120 字摘要，APP 展示/独立源分析复用可省 token；G5 关闭或未入池为 "" |
| firstSeenAt / lastSeenAt / appearCount | first_time / last_time / count | 索引与去重 |

**摘要的落点**（v3.3 按批注定稿）：摘要挂**条目级字段**（上表 summary，index.json 与 days 均携带）；**截断全文不持久化**（批注：APP 不消费截断文本）——APP 端独立源分析需要全文时自行抓取（可直连 Jina 免费通道）；days/{date}.json 除条目外携带当天全部 aiBlocks（含 7.4 的 diff 区块）。

**四个区的数据来源**（全部取自流水线既有内存对象，json_exporter 不再查库）：

| JSON 区 | 数据源 | 对应 HTML region |
|---|---|---|
| news[] | `_detect_new_titles_impl` 结果（{source_id:{title:NewsItem}}）按源分组 | region=new_items |
| hotlist[] | 主区分组数据（generate_html 的同源输入，已含分组与排序） | region=hotlist |
| rss[] | RSS 命中数据按 feed 分组 | region=rss |
| sources[] | standalone 输入数据（display=pinned 的整榜） | region=standalone |

### 6.3 新模块 report/json_exporter.py（~260 行）

```python
class JsonExporter:
    def __init__(self, storage_manager, timezone, retention_days): ...
    def export(self, *, generated_at, report_mode, stats_blocks,
               news_map, hotlist_groups, rss_groups, standalone_groups,
               ai_result: AIAnalysisResult | None) -> None:
        """组装契约 dict → 写 index.json（内存对象组装，不查库）；
        天级聚合由 storage.aggregate_day(date) 查库生成 → 覆盖写
        days/<date>.json + days.json 索引（单进程串行，无文件锁）。"""
```

- 纯单向转换，零业务逻辑、零 SQL；字段缺失一律 `null` 不省略键（APP 端解构安全）；
- aiBlocks：`ai_result is None or not ai_result.success` 时输出 `[]`（APP 显示"暂无分析"）；
- 时间统一 tz-aware，序列化 `isoformat()`。

### 6.4 接线（__main__.py +7 行，storage/manager.py +40 行）

```python
# _run_analysis_pipeline 内，ctx.generate_html(...) 之后：
if self.ctx.storage.json_enabled:
    self.ctx.json_exporter.export(
        generated_at=now, report_mode=schedule.report_mode,
        stats_blocks=stats_blocks, news_map=new_map,
        hotlist_groups=hotlist_groups, rss_groups=rss_groups,
        standalone_groups=standalone_data, ai_result=ai_result)
```

StorageManager：
- `__init__` 读 `storage.formats.json` → `self.json_enabled`；
- 新增 `save_json_report(payload: dict, filename: str, subdir: str)`：local 写盘 / remote 走同一上传通道；路径规则与 save_html_report 镜像；
- 新增 `aggregate_day(date) -> dict`：查库 union 当天全部条目（含 summary/fulltext 列）+ 当天 aiBlocks + 各轮计数曲线，供天级文件写入。

### 6.5 测试

- tests/test_json_exporter.py：构造内存 NewsItem/RSSItem/AIAnalysisResult 假对象 → export → 断言契约字段、null 键齐全、aiBlocks 文本化、summary 字段注入（约 8 例）；
- tests/test_day_aggregate.py：库中两条不同时刻入榜条目 + 当天 aiBlocks → aggregate_day → 断言 union、计数曲线、diff 区块透传（约 4 例）；
- 集成验证：真实跑两轮 → `python -m json.tool output/index.json` 与 `json/days/<today>.json` → 对照 APP extractAll 输出字段逐个核对（九字段+八预留）。

---

## 7. 设计四：调度（G4，零代码纯配置）

### 7.1 配置

config.yaml：

```yaml
schedule:
  enabled: true
  preset: "custom"
```

timeline.yaml `custom:` 段：

```yaml
custom:
  default:                          # 窗口外/未命中 period 时
    collect: true                   # 每小时都采集
    analyze: false
    ai_mode: "current"
    push: false
    report_mode: "current"
    once: { analyze: false, push: false }
  periods:
    morning: { name: "早间分析", start: "08:00", end: "09:00",
               analyze: true, ai_mode: "current", report_mode: "current",
               once: { analyze: true, push: false } }
    noon:    { name: "午间分析", start: "12:00", end: "14:00",
               analyze: true, ai_mode: "current", report_mode: "current",
               once: { analyze: true, push: false } }
    evening: { name: "晚间汇总", start: "20:00", end: "21:00",
               analyze: true, ai_mode: "daily",  report_mode: "daily",
               once: { analyze: true, push: false } }
  day_plans:
    all_day: { periods: ["morning", "noon", "evening"] }
  week_map: { 1: all_day, 2: all_day, 3: all_day, 4: all_day,
              5: all_day, 6: all_day, 7: all_day }
```

### 7.2 运行时行为表（复用上游机制，无新代码）

| 触发 | 窗口 | collect | 筛选 | 分析 | 分析模型 | 输出 |
|---|---|---|---|---|---|---|
| cron 每小时 | 窗口外 | ✔ | ✔（cheap） | ✘ | — | HTML + JSON |
| 08:xx 首次命中 morning | 窗口内 once.analyze | ✔ | ✔ | ✔（一次） | strong | HTML + JSON（含 aiBlocks） |
| 08:xx 再次运行 | once 去重已记录 | ✔ | ✔ | ✘ | — | HTML + JSON |
| 同理 noon / evening | | | | | | evening 用 daily 模式 |

依据：`_run_ai_analysis` L329 `schedule.analyze` 拦截 + L333-340 once 去重（storage `has_period_executed`）——机制上游已备齐，本设计只是喂配置。
部署：服务器 crontab `0 * * * *  cd /path && uv run python -m trendradar`（或 systemd timer）。

### 7.3 峰谷对齐（DeepSeek 峰谷定价，2026-08-17 起生效）

- 官方规则：**工作日（周一至五，非节假日）9:00–12:00、14:00–18:00 为高峰**；其余时间（含周末全天）为闲时，价格减半
- 三窗口对照：早 08:00–09:00 ✓ 闲时｜午 12:00–14:00 ✓（正是两高峰段间隙）｜晚 20:00–21:00 ✓ ——**全链路 AI（筛选/摘要/分析）按闲时半价计费**，无需凌晨独立任务，摘要在窗口内随采集顺带完成
- 约束：早窗 AI 任务在 08:40 前完成（单次分析秒级耗时，风险仅在启动时刻贴 09:00 边缘 + 超时重试跨峰）
- 若换用非峰谷计费的厂商，此项无感，改 profiles 即可

### 7.4 AI 分析变更趋势（diff，v3.3 批注新增）

**动机**（批注）：一天三次分析各自独立，早/午/晚之间的"结论变化"本身是高价值信息——如 outlook 由乐观转谨慎、某争议升温、新增信号。让 AI 对比相邻两次结果并归因，产出"变更趋势"区块。

- 触发：G4 三窗口每轮 AI 分析完成后，若当天库中已存在上一次分析结果，则做一次 diff 调用；当天第一次无对照、跳过；**跨天对比默认不做**（早晚分析各自独立，数据可比性弱）
- 输入：上次 + 本次 AIAnalysisResult 文本化（各 ~2.5k tok）+ 对比指令（~0.5k），共 ~5.5k tok/次
- 输出（结构化）：`{comparedWith, hasChange, changes:[{dimension, before, after, cause, involvedTitles[]}], summary}`，维度对齐 AIAnalysisResult 字段（core_trends / sentiment / signals / rss_insights / search_insights / outlook）
- prompt 明确约束"无实质变化时输出 hasChange:false"，防止硬凑差异；diff 定位为辅助区块（APP 可折叠卡片，不进主视图）
- 模型：roles.`ai_diff` 默认绑 strong（归因是分析性任务）；2 次/天 ≈ 13k 等效 tok ≈ ¥0.06/天（见 8.5）
- 落点：**现算不落新表**（读库中上一次 ai_blocks 反序列化即可），结果作为本次 aiBlocks 的 `diff` 键进 index.json 与 days/{date}.json
- 降级：diff 调用失败仅少一个区块，不影响本次分析结果；开关 `ai.ai_diff.enabled`（默认 true，关闭即回三次独立分析）

---

## 8. 设计五：正文双层摘要（G5）

### 8.1 问题与方案

现状：筛选（filter.py L343 `"{id}. [{source}] {title}"`）与分析（analyzer.py）均为标题级输入，不读文章。方案为 **map-reduce 双层摘要**——正文只在漏斗末端进入一次，分析读摘要：

```
AI 筛选（标题级，~30 tok/条，日 ~1200 条新增）
   ↓ 通过筛选、进入 Top-12 池（摘要缓存，同 URL 不重复）
① enrich：read_article 抓正文 → 截断 1500 字 → cheap/local 出 80~120 字结构化摘要
   ↓
② analysis：reduce 读全部摘要跨篇分析（不再碰正文、不再抓网页）
```

筛选环节故意不读正文：a) 1200 条 × 2k tok ≈ 2.4M tok/天，成本爆炸；b) 筛选要回答的只是"分类 + 值不值得进池"，热榜位次本身已是强信号。读正文提升的是**分析深度**，放在漏斗末端只花 12~20 篇/天的钱。

### 8.2 处理链与降级

| 步 | 动作 | 失败行为 |
|---|---|---|
| 抓取 | `read_article(url)`，DeepSeek Fetch → Jina Reader auto 回退 | 该篇降级为标题级参与分析，主流程不断 |
| 截断 | 正文取前 1500 字 | — |
| map 摘要 | cheap/local 模型，固定模板，输出 80~120 字（主体/事件/关键数字/兴趣关联） | 同上降级 |
| 缓存 | 写 article_contents 表；命中则跳过抓取与 map | — |
| reduce | 分析 prompt 中对应条目由标题级升级为摘要级 | 无感知，AIAnalysisResult 结构不变 |

时序：抓取与摘要跟随三分析窗口执行（三窗口均落 DeepSeek 闲时，见 7.3），不做凌晨独立任务。故障隔离：enrich 层失败不污染分析主流程。

### 8.3 抓取通道与风控

| 通道 | 端点 | 谁去抓目标网页 | 说明 |
|---|---|---|---|
| DeepSeek Fetch（首选） | `{api_base}/v1/tools/fetch` | DeepSeek 机房 | key 与 chat 共用 |
| Jina Reader（回退） | `r.jina.ai/{url}` | Jina 机房 | 免费，article_reader 已内置 5 秒/篇节流、批量≤5 |

- **不用** DeepSeek Search（`/v1/tools/search`）：URL 在筛选阶段已由热榜/RSS 数据自带，只有"读"没有"找"
- 复用方式：`from mcp_server.tools.article_reader import read_article`——**模块级 import；MCP 服务（server.py/FastMCP）不运行、不部署**
- 风控评估：个人服务器 IP 不接触目标站点（第三方代抓）；日抓取量仅 12~20 篇 + 5 秒节流，远低于 Jina 免费档 100 RPM；强反爬站点（公众号等）拿不到正文走降级。主程序数据面（newsnow 聚合 API、RSS feed）均为协议内行为

### 8.4 模型选型（2026-12 实价，DeepSeek 闲时=高峰一半）

| 角色 | 档案 | 模型 | 输入价/百万 tok（闲时） |
|---|---|---|---|
| filter / enrich / translation | cheap | `deepseek/deepseek-flash` | ~¥1（前缀缓存命中 ¥0.04 级） |
| enrich（可选零成本） | local | `ollama_chat/qwen3:8b` | 0 |
| analysis | strong | `deepseek/deepseek-v4-pro` | ~¥4.75（高峰 ~¥9.5） |

- 筛选 prompt 前缀固定（指令+兴趣+few-shot）→ 吃 DeepSeek 前缀缓存红利，实际成本远低于标价
- LiteLLM 未收录新模型名时：`openai/<model>` + `api_base` 指向 OpenAI 兼容端点绕过（官方/火山方舟/硅基流动均可，config 已支持 api_base）
- 价格以官方定价页实时为准；`--ping-ai` 逐档案验证连通

### 8.5 token 估算公式（等效输入 tok，输出 ×2 折算）

| 环节 | 算式 | 日等效 |
|---|---|---|
| 筛选 | 1200 条×30 + 6 批×2k prompt + 输出 1200×20×2 | ~100k |
| map | 17 篇 × (2k 正文 + 0.3k 指令 + 0.2k 输出×2) | ~45k |
| reduce | 3 次 × (3k prompt + 1k 摘要 + 2.5k 输出×2) | ~30k |
| 分析 diff（7.4） | 2 次 × (2.5k 前次 + 2.5k 本次 + 0.5k 指令 + 0.4k 输出×2) | ~13k |
| **合计** | | **~188k ≈ ¥0.35/天 ≈ 10 元/月** |

- 关键前提：AI 筛选只处理**新增**（`_collect_pending_news` 去重；批大小 batch_size=200，filter.py L48），非每轮全量重筛
- 假设参数（日新增 1200 条、批 prompt 2k、Top-12 日新增 17 篇）校准方式：实施后每次调用打一行 `usage.prompt_tokens/completion_tokens` 日志，跑一周换实数
- 敏感性：全部假设 ×2 → ~18 元/月，结论（个位数到十几元/月）不变

### 8.6 配置增量

```yaml
ai:
  roles:
    enrich: "cheap"          # G5 摘要角色；roles 缺省或本行缺省 → G5 整体关闭（上游行为）
  enrich:                    # G5 开关段
    enabled: false           # 默认关；实施步骤 5 完成后按需开
    top_k: 12                # 参与摘要的每日文章池上限
    max_chars: 1500          # 正文截断
    summary_max_chars: 120   # 摘要长度上限
```

### 8.7 新模块与缓存表

- `ai/content_enricher.py`（~150 行）：构造时 `_resolve_ai_config(ai_config, "enrich")`（同 4.3 模式，AIClient 零改动）；输入筛选后条目，输出 `{url: summary}` 映射
- 持久化表 `article_contents`（storage 层 SQLite，按批注摘要+全文都保存）：`url TEXT PRIMARY KEY, title, summary, fulltext, enriched_at, model`——summary 为 80~120 字摘要，fulltext 为截断后 1500 字正文；同 URL 永不重抓；保留天数随 STORAGE_RETENTION_DAYS
- 进契约：summary 注入 JSON 条目级字段（6.2），fulltext 进 days/{date}.json 的 fulltexts 区块；index.json 不带全文（体积）
- 接线：`filter_pipeline` 筛选完成后、`_run_ai_analysis` 构造 analyzer 前，取当日进池且无缓存的 URL 逐篇 enrich（节流沿用 article_reader）

### 8.8 筛选质量增强（零抓取成本）

- RSS 条目筛选输入附加 `summary`（RSSItem 自带源站 feed 摘要，截断 200 字）——filter.py L343 的输入构造对 rss 条目追加该字段
- 边界样本二审（弱命中补抓正文再判一次）：**不默认开**，先跑通主漏斗看筛选准确率再评估

### 8.9 测试门禁

`tests/test_content_enricher.py`：缓存命中不重抓 / 降级链（Fetch 假失败→Jina→None→标题级）/ 截断 / prompt 组装 / enrich 关闭时零 AI 调用。契约不变：AIAnalysisResult 结构不动，仅 reduce 输入源升级。

---

## 9. APP 协同（摘要，详设计在 APP 仓库执行）

- **两层信息架构**：精选层 = TrendRadar 产出（index.json → APP 看板/热榜 tab）；广度层 = APP 本地 RssDb（信源 tab，与 JSON 解耦）。
- **APP 端迁移 7 步**：data-client.js（JSON 优先、DOM 兜底）→ DATA 直连（契约 1:1 零映射）→ 历史回看改 `json/days.json` + `json/days/{date}.json` 天级（shell.js:6031 正则同步改）→ generatedAt 直读 → 独立源分析（按 sourceId/sourceType 过滤，条目自带 summary 可先读摘要、需全文再自行抓取）→ 可选复活搜索 → 稳定后删 DOM 提取器（~400 行）。
- **三 tab 结构**：看板（stats+aiBlocks 洞察卡+news）/ 热榜（hotlist+rss 分类整合+sources 筛选胶囊）/ 信源（本地订阅）。V185 语义口径锁定不得回退。
- 过渡期 1-2 周：JSON fetch 失败回落 DOM，稳定后退役。

---

## 10. 兼容性与上游合并策略

1. **默认零行为变化**：`ai.profiles/roles` 缺省、`source_policy` 缺省、`storage.formats.json=false` 时，运行路径与上游一致（source_policy.is_configured() 短路全部钩子）；
2. 分支模型（三层，2026-12-02 定稿）：`master` 只镜像上游（fork 定期 Sync fork，本地 `--ff-only`），定制全部在 `custom`（代码 + 功能级配置：新键结构/注释示例/默认关闭）；服务端从 `custom` 切出私有 `deploy` 分支——**只在服务端存在、只改部署态配置（启用开关/真实 feeds/个性化）、不改代码**；更新流程 = `custom` 合入 `deploy`（merge 保留 deploy 配置层）→ 重启服务。冲突规避约定：`custom` 上的配置改动限于功能结构与示例，部署态改动全部落 `deploy`；同段冲突时键结构取 `custom`、启用值取 `deploy`。`git config rerere.enabled true`；同步后必跑 `git diff upstream/master -- config/` + unittest + `--doctor`；deploy 分支无远端备份，服务端需自行定期备份 `config/`（含未提交变更风险自负）；
3. 不碰 html.py / splitter.py / sqlite_mixin.py / analytics.py；`version` 文件不改（新版本提示保留）；
4. 配置冲突（上游也常改 config.yaml）：手解时保两段语义即可，本设计新增键均为**独立新增段/键**，无键值覆盖。

---

## 11. 实施计划（每步带验证门禁）

| 步 | 内容 | 产出 | 验证门禁 |
|---|---|---|---|
| 1 | G1 模型档案 | loader `_resolve_ai_config` + 3 构造点 + doctor 扩展 + test_ai_profiles.py | unittest 全绿；`--doctor` 输出各档案 ✓；日志确认 filter/analysis 各走各 model |
| 2 | G2 source_policy | source_policy.py + context 接线 + filter_pipeline/`__main__` 钩子 + test_source_policy.py | unittest 全绿；手动场景：pinned+filter:false 源 → 独立展示有、筛选无、分析无；**确认关键词筛选路径同样被过滤** |
| 3 | G3 JSON 导出（天级历史） | json_exporter.py + StorageManager.save_json_report/aggregate_day + `__main__` 接线 + test_json_exporter/test_day_aggregate | unittest 全绿；真实跑两轮 json.tool 校验 index.json 与 days/{date}.json（union 生效、二次运行覆盖写）+ 与 APP extractAll 字段 1:1 核对（九+八字段） |
| 4 | G4 调度 + 7.4 分析 diff | config.yaml + timeline.yaml custom 段 + `__main__` 分析点改造 + diff 环节 | `--show-schedule` 三 period 命中；连跑日志确认每天恰 3 次分析、0 推送；当日第二次起 aiBlocks 带 diff 区块 |
| 5 | G5 双层摘要 | ai/content_enricher.py + article_contents 表（summary）+ `__main__` 接线 + roles.enrich + test_content_enricher.py | unittest 全绿；真实跑一轮：日志可见 Fetch/Jina 通道选择、二次运行命中缓存不重抓、断网降级标题级；summary 出现在 index.json 条目并落库；usage 日志输出 tokens |
| 6 | 文档与配置注释 | config.yaml 新键中文注释、README 补一节 | 评审 |

每步一个 commit（`custom: G1 ...`），可独立 revert。

### 实施状态（2026-12-02 全部完成）

| 步 | 状态 | commit |
|---|---|---|
| G1 模型档案 | ✅ | 2c1972d |
| G2 source_policy | ✅ | d7e6341 |
| G3 JSON 导出 | ✅（当轮快照镜像按批注 23 取消，只留 index/days/days.json） | 50ef917 + 收尾 |
| G4 调度 + diff | ✅（三窗口调度冒烟 5 时刻全对，push 全程 false） | b05292d |
| G5 双层摘要 | ✅（enrich 门默认关闭；104 单测全绿） | 9b3d877 |
| 文档与配置注释 | ✅ config.yaml 注释随各步完成；README 补节暂缓 | — |

G3/APP 核对（步骤 3 验证项）：index 契约与 APP `extractAll()` DATA 产物 1:1——九字段（title/url/source/rank/trend/time/count/rankTimeline/rankSource）+ 八预留字段（sourceId/sourceType/isNew/relevanceScore/summary/firstSeenAt/lastSeenAt/appearCount）、组 `{name,count,items}`、`generatedAt` `MM-DD HH:MM` 格式、aiBlocks `{title,content}`、stats `{label,value}` 均符合 6.2；APP 现仍走 DOM 提取，切 JSON 时仅需适配 aiBlocks.html→content 与 stats 渲染。

## 12. 风险清单

| 风险 | 缓解 |
|---|---|
| 关键词筛选路径不经 filter_pipeline，G2 漏过滤 | 步骤 2 显式验证项；漏则补 `__main__` 取数处同型过滤 |
| trend 字段口径与 html.py 展示不一致 | 步骤 3 以 html.py 实际算法对齐，单测固定样例 |
| history.json 并发写 | 单进程串行（cron 触发），文档注明勿并行实例 |
| AI 筛选/分析提示词随上游演进 | 本设计不改 prompt，模型替换不影响上游语义 |
| 档案 key 泄漏 | api_key 优先 env（api_key_env），文档建议不用字面量 |
| G5 抓不到正文（强反爬站点、Fetch/Jina 双挂） | 降级标题级参与分析，主流程不断；摘要缓存避免重试风暴 |
| G5 成本失控（正文超长/进池文章爆量） | top_k=12 + 截断 1500 字硬上限 + usage 日汇总日志，超阈值 warning 不熔断 |
| 新模型名 LiteLLM 未收录 | `openai/<model>` + api_base 指向兼容端点绕过；`--ping-ai` 验证 |

## 13. 决策记录（含历史确认项）

1. source_policy 集中式（按源 id 索引）；2. display 四值 main/pinned/both/hidden 全保留；3. filter:false 源深度分析交 APP；4. ai.profiles + ai.roles 结构；5. 独立源分析在 APP 端；6. 分析维持标题级输入；7. 早/午/晚三次分析、全程不推送；8. 热榜/RSS tab 不整合（html.py 风险不值）；9. 自部署（cron/systemd，不用 GitHub Actions，试用逻辑无影响）；10. JSON 为 APP 唯一数据契约，DOM 过渡后退役，历史镜像 json/<date>/<hh-mm>.json + history.json；11. 契约 v3 1:1 对齐 APP DATA 模型（camelCase、九+七字段），组名稳定唯一；12. 两层信息架构（精选层/广度层），RSS 订阅本地化，仓库 JSON 保留 rss 区块；13. V185 口径锁定；14. APP 收敛三 tab（AI tab 并入看板），契约不感知 tab；15. AIClient 零改动，角色解析在构造调用方完成；16. doctor 仅配置校验（修正），可选 --ping-ai 发最小请求。17. G5 双层摘要：筛选维持标题级，Top-12 池正文→map 摘要（缓存）→reduce 读摘要，抓取/摘要与分析故障互相隔离。18. 抓取复用 mcp_server/tools/article_reader.py 模块（MCP 服务不运行、不部署），链路 DeepSeek Fetch→Jina→标题级降级；不用 DeepSeek Search（URL 已知，无搜索需求）。19. 模型选型（2026-12 实价）：cheap=deepseek-flash、strong=deepseek-v4-pro、local=ollama qwen3:8b 可选；RSS 筛选附 summary 为零成本增强，边界样本二审不默认开。20. 调度窗口定稿 08:00-09:00 / 12:00-14:00 / 20:00-21:00，全落 DeepSeek 闲时（工作日高峰仅 9-12/14-18）享半价；早窗 AI 任务 08:40 前完成防跨峰。21. token 估算口径：等效输入 tok（输出×2 折算），筛选 ~100k + map ~45k + reduce ~30k ≈ ¥0.3/天 ≈ 9 元/月；实施后以 litellm usage 日志校准。22. 摘要缓存表 article_contents（url 主键，同 URL 永不重抓）；G5 默认 enabled:false 保持上游行为。23. 历史 JSON 天级化（批注）：取消半小时镜像与 history.json runs 追加，改为 days.json 索引 + days/{date}.json 当天聚合（union 当天条目 + 当天全部 aiBlocks + 计数曲线），APP 历史回看走天级。24. 截断全文不持久化（v3.3 批注）：APP 不消费截断文本——summary 进条目级契约字段（index.json + days 均携带），全文不落库、不进 JSON，独立源分析需全文时 APP 端自行抓取。25. AI 分析变更趋势 diff（v3.3 批注新增，7.4）：同天内相邻两次分析对比归因（roles.ai_diff 默认 strong），现算不落新表、作为 aiBlocks.diff 进 JSON；hasChange:false 防硬凑；跨天对比默认不做；失败不影响主分析。26. 配置随仓库提交（2026-12-02 定稿，取代同日"配置不入 git"的尝试）：定制必然改变 config.yaml/timeline.yaml，故配置修改随 custom 分支提交；仓库内配置执行脱敏红线——AI key 一律 api_key_env 环境变量占位、不写真实 webhook/token/服务器地址，推送段保持上游示例；真实凭据只在服务器以环境变量注入。
