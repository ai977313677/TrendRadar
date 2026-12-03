# TrendRadar 数据接口说明（前端对接用）

> 契约版本：`version: 3`
> 接口地址：`https://xhs.miaokit.tech/json/index.json`
> 更新频率：每 15 分钟全量重写一次（不是追加，整文件替换）
> 响应体量：约 400~450 KB（未压缩，建议服务端开 gzip）
> 鉴权：无。静态文件，GET 即可。
> 跨域：WebView / PWA 需要服务端返回 `Access-Control-Allow-Origin`

---

## 1. 顶层结构

```json
{
  "version": 3,
  "generatedAt": "12-03 16:02",
  "generatedAtIso": "2026-12-03T16:02:19.348383+08:00",
  "reportMode": "current",
  "stats": [ { "label": "热榜总量", "value": 432 } ],
  "news":    [ { "id": "baidu", "name": "", "count": 3, "items": [/* Item */] } ],
  "hotlist": [ { "id": "推理成本与端侧AI", "name": "推理成本与端侧AI", "count": 1, "items": [/* Item */] } ],
  "rss":     [ { "id": "推理成本与端侧AI", "name": "推理成本与端侧AI", "count": 1, "items": [/* Item */] } ],
  "sources": {
    "platforms": [ { "id": "wallstreetcn-hot", "name": "华尔街见闻", "count": 10, "items": [/* Item */] } ],
    "rssFeeds":  [ { "id": "36kr-rss", "name": "36氪", "count": 30, "items": [/* Item */] } ]
  },
  "aiBlocks": [],
  "aiDiff": null,
  "counts": {
    "hotlistTotal": 432, "hotlistMatched": 2,
    "rssTotal": 206, "rssMatched": 3,
    "searchTotal": 0, "searchMatched": 0
  }
}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `version` | int | 契约版本，当前固定 `3` |
| `generatedAt` | string | `"MM-DD HH:mm"`，**没有年份**，只用于展示 |
| `generatedAtIso` | string | 完整 ISO8601（带 `+08:00`），判断是否更新用它 |
| `reportMode` | string | 当前固定 `"current"` |
| `stats` | array | 顶部的 4 个统计卡片 `{label, value}` |
| `news` | array | 本轮**新增**标题，按平台分组 |
| `hotlist` | array | **AI 筛选后**的热榜，按**标签**分组 |
| `rss` | array | **AI 筛选后**的 RSS，按**标签**分组 |
| `sources` | object | **未筛选的全量榜单**，按平台 / RSS 源分组 |
| `aiBlocks` | array | AI 分析卡片，非分析时段为 `[]` |
| `aiDiff` | object\|null | 与上一轮分析的差异，首轮或非分析时段为 `null` |
| `counts` | object | 各数据源的匹配计数 |

---

## 2. 四个区块的语义（最容易理解错的地方）

| | `news` | `hotlist` | `rss` | `sources` |
|---|---|---|---|---|
| 是什么 | 本轮新增标题 | 精选热榜 | 精选资讯 | 全量榜单 |
| 经过 AI 筛选 | 否 | **是** | **是** | 否 |
| 分组维度 | 平台 | 标签 | 标签 | 平台 / RSS 源 |
| `group.id` | 平台 id（`baidu`） | **标签名**（`推理成本与端侧AI`） | **标签名** | 平台 id |
| `group.name` | **空串** | 标签名 | 标签名 | 平台中文名 |
| 建议用途 | 红点 / 角标 | 首页推荐流 | 资讯流 | 「全部榜单」页、趋势图 |

> ⚠️ `hotlist` / `rss` 是「筛选后的少量结果」（当前实测各 2~3 条），**不是**全部榜单。
> 想展示「11 个平台各自的完整热榜」，只能用 `sources.platforms`；RSS 全量用 `sources.rssFeeds`。

---

## 3. Item 字段（`items[]` 里统一对象）

**17 个键永远存在，缺数据时为 `null`（不会省略键）。**

| 字段 | 类型 | 说明 |
|---|---|---|
| `title` | string | 标题，永不为空 |
| `url` | string | 原文链接（可能为空串） |
| `source` | string | 来源中文名。**`news` 和 `sources` 里实测为空串** |
| `rank` | int\|null | 当前排名；RSS 条目恒 `null` |
| `trend` | `"up"`\|`"down"`\|null | 排名变化；**没有 `"new"` 这个值** |
| `time` | string\|null | 见第 4 节，**格式不统一** |
| `count` | int\|null | 在榜出现次数 |
| `rankTimeline` | array\|null | `[{time, rank}]`，**只有 `sources` 里有值** |
| `rankSource` | string | 榜单来源 id（兼容字段，同 `sourceId`） |
| `sourceId` | string | 平台 / 源 id |
| `sourceType` | `"hotlist"`\|`"rss"` | 数据类型 |
| `isNew` | bool\|null | 是否本轮新增；`news` / `sources` 里为 `null` |
| `relevanceScore` | float\|null | 相关度 0~1，**当前版本恒 `null`** |
| `summary` | string\|null | 摘要，**当前版本恒 `null`** |
| `firstSeenAt` | string\|null | 首次上榜时间，**只有 `sources` 有值** |
| `lastSeenAt` | string\|null | 最后上榜时间，**只有 `sources` 有值** |
| `appearCount` | int\|null | 同 `count`，兼容字段 |

### 各区字段实测差异

| 字段 | `news` | `hotlist` | `rss` | `sources` |
|---|---|---|---|---|
| `source` | `""` 空串 | 中文名 | 中文名 | `""` 空串 |
| `rank` | int | int | `null` | int / `null` |
| `time` | `null` | `"[13:25 ~ 16:01]"` 区间串 | `"12-03 14:16"` | `"16-01"` |
| `count` | `null` | int | int | int / `null` |
| `rankTimeline` | `null` | `null` | `null` | **有值** |
| `isNew` | `null` | bool | bool | `null` |

### 真实样本（原样摘录）

```json
// sources.platforms[].items[] —— 唯一带完整轨迹的
{
  "title": "黄仁勋听证风波扰动AI交易，英伟达跌3%，美股科技普跌，道指逆势七连涨，金价走V",
  "url": "https://wallstreetcn.com/articles/3787163",
  "source": "",
  "rank": 1,
  "trend": null,
  "time": "16-01",
  "count": 7,
  "rankTimeline": [
    { "time": "13-25", "rank": 1 },
    { "time": "13-31", "rank": 1 },
    { "time": "14-01", "rank": 1 },
    { "time": "14-31", "rank": 1 },
    { "time": "15-01", "rank": 1 },
    { "time": "15-31", "rank": 1 },
    { "time": "16-01", "rank": 1 }
  ],
  "rankSource": "wallstreetcn-hot",
  "sourceId": "wallstreetcn-hot",
  "sourceType": "hotlist",
  "isNew": null,
  "relevanceScore": null,
  "summary": null,
  "firstSeenAt": "13-25",
  "lastSeenAt": "16-01",
  "appearCount": 7
}
```

```json
// hotlist[].items[]
{
  "title": "DeepSeek开源昇腾推理代码 国产算力明年或“挑大梁” 产能瓶颈成决胜关键|深度",
  "url": "https://www.cls.cn/detail/2551431",
  "source": "财联社热门",
  "rank": 12,
  "trend": "up",
  "time": "[13:25 ~ 16:01]",
  "count": 7,
  "rankTimeline": null,
  "sourceId": "cls-hot",
  "sourceType": "hotlist",
  "isNew": false,
  "appearCount": 7
}
```

---

## 4. ⚠️ 时间字段的五种格式（必读）

同一个 `time` 字段，不同区块格式完全不同，**不能直接 `new Date()` 或 `split(':')`**：

| 格式 | 示例 | 出现位置 |
|---|---|---|
| `HH-MM`（连字符） | `"16-01"` | `sources` 的 `time`、**所有** `rankTimeline[].time`、`firstSeenAt`、`lastSeenAt` |
| 区间串 | `"[13:25 ~ 16:01]"` | `hotlist[].items[].time` |
| 带日期 | `"12-03 14:16"` | `rss[].items[].time` |
| `HH:mm`（冒号） | `"16:01"` | 少数来源 |
| `null` | `null` | `news[].items[].time` 全部 |

统一解析函数：

```js
// 兼容 "16-01" / "13:25" / "12-03 14:16" / "[13:25 ~ 16:01]"
// 返回 "HH:mm" 或 null
export function normTime(s) {
  if (typeof s !== 'string') return null;
  const m = s.match(/(\d{1,2})[-:](\d{1,2})/); // 取第一组
  return m ? `${m[1].padStart(2, '0')}:${m[2].padStart(2, '0')}` : null;
}

// 区间串取结束时间（用于"最后更新时间"展示）
export function rangeEnd(s) {
  if (typeof s !== 'string') return null;
  const m = s.match(/~\s*(\d{1,2})[-:](\d{1,2})/);
  return m ? `${m[1].padStart(2, '0')}:${m[2].padStart(2, '0')}` : normTime(s);
}
```

---

## 5. 趋势图正确取数方式

`hotlist` / `rss` / `news` 的 `rankTimeline` **实测全部是 `null`**，直接 `.map()` 会报错或被框架兜底成 `undefined`。

```js
// 1) 先构建全量索引（来自 sources）
const pool = [
  ...(data.sources?.platforms ?? []),
  ...(data.sources?.rssFeeds ?? []),
].flatMap(g => g.items ?? []);

// 2) 取某个 item 的轨迹：自身 → 回退到 sources 里按 url / title 匹配
export function getTimeline(item, pool) {
  let tl = item?.rankTimeline;

  if (!Array.isArray(tl) || tl.length === 0) {
    const hit = pool.find(x =>
      (item?.url && x.url === item.url) || (x.title && x.title === item?.title)
    );
    tl = hit?.rankTimeline;
  }

  if (!Array.isArray(tl)) return [];           // 关键：判空，不要直接 .map
  return tl
    .map(p => ({ time: normTime(p.time), rank: p.rank }))
    .filter(p => p.time && typeof p.rank === 'number');
}
```

**结论：做排名曲线 / 趋势记录，全部用 `sources` 的数据；`hotlist`、`rss` 只当列表用。**

---

## 6. `aiBlocks` 与 `aiDiff`

```json
// 有分析结果时
"aiBlocks": [
  { "title": "核心趋势", "content": "Markdown 文本" },
  { "title": "情绪与争议", "content": "..." }
]

// 与上一轮对比
"aiDiff": {
  "success": true,
  "comparedWith": "12:13",
  "hasChange": true,
  "changes": [ { "aspect": "AI 算力", "change": "由中性转积极" } ],
  "summary": "整体情绪小幅转正"
}
```

- `aiBlocks` 最多 6 块，`title` 固定为：`核心趋势`、`情绪与争议`、`机会与信号`、`RSS 洞察`、`搜索洞察`、`展望与策略`
- `content` 是 **Markdown**，需要渲染
- **只在 AI 分析时段（08:00-09:00 / 12:00-14:00 / 20:00-21:00）才有内容**，其余时段 `aiBlocks: []`、`aiDiff: null`
- `aiDiff` 为 `null` 表示「当天首轮分析」，不是错误

前端必须能处理空数组和 `null`，否则整块 UI 会空白或崩。

---

## 7. `sources` 的额外注意点

- `sources.platforms` / `sources.rssFeeds` 的 `items` 是**整榜全量**（当前实测 235 条 / 10 个平台），比 `hotlist` 大两个数量级
- 其 `items[].source` **是空串**，来源名要从 `group.name` 取（`"华尔街见闻"`）
- `group.id` 才是机器可用的 id（`wallstreetcn-hot`、`36kr-rss`）
- 平台数量会变（本轮 10 个，配置 11 个，某个源抓取失败就不会出现），不要写死

---

## 8. 前端常见的 7 个误解

| # | 误解 | 实际 |
|---|---|---|
| 1 | `hotlist` 是全部热榜 | 是 **AI 筛选后**的 2~3 条；全量在 `sources` |
| 2 | `hotlist` 按平台分组 | 按**标签**分组，`group.id` 是中文标签名 |
| 3 | `rankTimeline` 所有 item 都有 | **只有 `sources`** 有，其余恒 `null` |
| 4 | `time` 是标准时间，可直接 `new Date()` | 五种格式，含 `16-01` 连字符，必须先 `normTime` |
| 5 | `group.name` 是平台名 | `news` 里是**空串**；平台名在 `sources` 的 group 上 |
| 6 | `aiBlocks` 一定有 6 个 | 非分析时段是 `[]`；`aiDiff` 会是 `null` |
| 7 | RSS 条目有排名 | RSS 的 `rank` 恒 `null`，排序用 `time` 或原始顺序 |

---

## 9. 建议的读取路径

```
启动 / 定时刷新
  └─ GET /json/index.json
      ├─ 顶部统计       → stats[]
      ├─ 首页推荐流     → hotlist[].items（按 rank 升序）
      ├─ 分类 Tab       → hotlist[].name（标签）
      ├─ 资讯流         → rss[].items
      ├─ 全部榜单页     → sources.platforms[] / sources.rssFeeds[]
      ├─ 新增角标       → news[].count 求和
      └─ AI 卡片        → aiBlocks[]（空则整块隐藏）
```

- 判断数据是否更新：比较 `generatedAtIso`（不要用 `generatedAt`，它没有年份且只有分钟）
- `counts.hotlistTotal` 是「总条数」，`counts.hotlistMatched` 是「筛选命中数」，两者差距很大是正常的

---

## 10. 可选：历史数据

除 `index.json` 外还有两个历史文件（非必须）：

| 文件 | 内容 |
|---|---|
| `/json/days.json` | `{version, days: [{date, newsCount, rssCount, aiRuns, matched}]}` |
| `/json/days/{YYYY-MM-DD}.json` | 当天全量并集 + `runs[]`（AI 轮次回放）+ `countCurve[]` + `fulltexts{}` |

`days/{date}.json` 的 `runs[]` 每项为 `{time, counts, aiBlocks, aiDiff}`，可用于「时间轴回放」。
