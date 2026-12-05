# coding=utf-8
"""
静态 JSON 导出器（定制 G3）

APP 唯一数据契约（契约 v3，全 camelCase，缺失值一律 null 不省略键）：
- index.json           当前快照（stats/news/hotlist/rss/sources/aiBlocks/counts/watchlistOverview）
- days.json            天级索引 [{date, newsCount, rssCount, aiRuns, matched}]
- days/{date}.json     天级聚合（当天 union 条目 + 各轮 runs + countCurve）
- {date}/{hh-mm}.json  当轮完整快照（与 index.json 同构，便于回放）
- watchlist.json       长期观察清单运行状态（定制 G7，连续研判）

本模块只负责构造 JSON 字符串；落盘/S3 统一委托 storage.save_json_report()。
"""

import json
from datetime import datetime
from typing import Any, Dict, List, Optional

from trendradar.report.helpers import calculate_rank_trend

INDEX_FILENAME = "index.json"
DAYS_INDEX_FILENAME = "days.json"

# AIAnalysisResult 文本字段 → aiBlocks 标题
_AI_BLOCK_FIELDS = (
    ("core_trends", "核心趋势"),
    ("sentiment_controversy", "情绪与争议"),
    ("signals", "机会与信号"),
    ("rss_insights", "RSS 洞察"),
    ("search_insights", "搜索洞察"),
    ("outlook_strategy", "展望与策略"),
)


def _day_item(
    item: Dict[str, Any], source_id: str, source_type: str,
    summaries: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """库内条目（NewsItem/RSSItem.to_dict）→ 契约条目"""
    timeline = item.get("rank_timeline") or []
    ranks = item.get("ranks") or []
    if source_type == "hotlist":
        rank = item.get("rank") or (ranks[-1] if ranks else None)
    else:
        rank = None
    url = (item.get("url") or "").strip()
    return {
        "title": item.get("title") or "",
        "url": item.get("url") or None,
        "source": item.get("source_name") or "",
        "rank": rank,
        "trend": calculate_rank_trend(rank_timeline=timeline or None, ranks=ranks or None),
        "time": item.get("last_time") or item.get("crawl_time") or None,
        "count": item.get("count"),
        "rankTimeline": timeline or None,
        "rankSource": source_id or None,
        "sourceId": source_id or None,
        "sourceType": source_type,
        "isNew": None,
        "relevanceScore": None,
        "summary": (summaries or {}).get(url) or item.get("summary") or None,
        "firstSeenAt": item.get("first_time") or None,
        "lastSeenAt": item.get("last_time") or None,
        "appearCount": item.get("count"),
    }


def _stat_item(
    t: Dict[str, Any], source_id: str, source_type: str,
    summaries: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """统计条目（count_word_frequency / count_rss_frequency 的 title_data）→ 契约条目"""
    timeline = t.get("rank_timeline") or []
    ranks = t.get("ranks") or []
    rank = ranks[0] if ranks else None
    is_new = t.get("is_new")
    url = (t.get("url") or "").strip()
    return {
        "title": t.get("title") or "",
        "url": t.get("url") or None,
        "source": t.get("source_name") or "",
        "rank": rank,
        "trend": calculate_rank_trend(rank_timeline=timeline or None, ranks=ranks or None),
        "time": t.get("time_display") or t.get("last_time") or t.get("crawl_time") or None,
        "count": t.get("count"),
        "rankTimeline": timeline or None,
        "rankSource": source_id or None,
        "sourceId": source_id or None,
        "sourceType": source_type,
        "isNew": bool(is_new) if is_new is not None else None,
        "relevanceScore": t.get("relevance_score"),
        "summary": (summaries or {}).get(url) or t.get("summary") or None,
        "firstSeenAt": t.get("first_time") or None,
        "lastSeenAt": t.get("last_time") or None,
        "appearCount": t.get("count"),
    }


def _ai_blocks(ai_result: Any) -> List[Dict[str, str]]:
    """AIAnalysisResult 文本字段 → aiBlocks 区块列表"""
    if ai_result is None or not getattr(ai_result, "success", False):
        return []
    blocks = []
    for attr, title in _AI_BLOCK_FIELDS:
        content = str(getattr(ai_result, attr, "") or "").strip()
        if content:
            blocks.append({"title": title, "content": content})
    return blocks


class PersistedAIAnalysis:
    """上一轮成功分析的持久化快照（定制 G6）

    非分析轮次复用最近一次成功分析：属性与 AIAnalysisResult 对齐，
    供 _ai_blocks() 直接读取；generated_at 用于 index.json 标注新鲜度。
    """

    def __init__(self, payload: Dict[str, Any]):
        self.success = True
        self.generated_at = str(payload.get("generatedAt") or "")
        title_to_attr = {title: attr for attr, title in _AI_BLOCK_FIELDS}
        for attr, _title in _AI_BLOCK_FIELDS:
            setattr(self, attr, "")
        for block in payload.get("aiBlocks") or []:
            attr = title_to_attr.get(block.get("title"))
            if attr:
                setattr(self, attr, str(block.get("content") or ""))


def _merge_timeline(base: Optional[List[Dict]], extra: Optional[List[Dict]]) -> List[Dict]:
    """按时间点合并两条排名时间线（同时间点后者优先）"""
    merged: Dict[str, Any] = {}
    for point in (base or []) + (extra or []):
        time = point.get("time")
        if time:
            merged[str(time)] = point.get("rank")
    return [
        {"time": time, "rank": rank}
        for time, rank in sorted(merged.items())
    ]


class JsonExporter:
    """构造契约 JSON 字符串；落盘委托 storage.save_json_report()"""

    def __init__(self, storage_manager):
        self._storage = storage_manager

    # ------------------------------------------------------------------
    # 主入口
    # ------------------------------------------------------------------
    def export(
        self,
        now: datetime,
        report_mode: str,
        new_titles: Optional[Dict] = None,
        hotlist_groups: Optional[List[Dict]] = None,
        rss_groups: Optional[List[Dict]] = None,
        standalone_data: Optional[Dict] = None,
        ai_result: Any = None,
        ai_diff: Optional[Dict[str, Any]] = None,
        counts: Optional[Dict[str, int]] = None,
        name_to_id: Optional[Dict[str, str]] = None,
        rss_name_to_id: Optional[Dict[str, str]] = None,
        summaries: Optional[Dict[str, str]] = None,
        fulltexts: Optional[Dict[str, str]] = None,
        watchlist_state: Optional[Dict[str, Any]] = None,
    ) -> Optional[str]:
        """导出全部契约文件；返回 index.json 的存储键（便于日志），失败返回 None"""
        try:
            name_to_id = name_to_id or {}
            rss_name_to_id = rss_name_to_id or {}
            counts = counts or {}

            # 长期观察清单（定制 G7）：分析轮次传入更新后的状态；
            # 非分析轮次回载已持久化状态，避免 index.json 的观察概览被覆盖丢失
            watchlist_state = watchlist_state or self._get("watchlist.json")
            if watchlist_state:
                self._put("watchlist.json", watchlist_state)
                from trendradar.ai.watchlist import build_watchlist_overview
                watchlist_overview, watchlist_updated_at = build_watchlist_overview(watchlist_state)
            else:
                watchlist_overview, watchlist_updated_at = [], None

            index = self._build_index(
                now, report_mode, new_titles, hotlist_groups, rss_groups,
                standalone_data, ai_result, ai_diff, counts, name_to_id, rss_name_to_id,
                summaries,
                watchlist_overview=watchlist_overview,
                watchlist_updated_at=watchlist_updated_at,
            )
            self._put(INDEX_FILENAME, index)

            day = self._build_day(now, ai_result, ai_diff, counts, summaries, fulltexts)
            self._put(f"days/{now.strftime('%Y-%m-%d')}.json", day)
            self._update_days_index(now, day)
            return INDEX_FILENAME
        except Exception as e:
            print(f"[JSON] 导出失败: {e}")
            return None

    # ------------------------------------------------------------------
    # index.json / 当轮快照
    # ------------------------------------------------------------------
    def _build_index(
        self, now, report_mode, new_titles, hotlist_groups, rss_groups,
        standalone_data, ai_result, ai_diff, counts, name_to_id, rss_name_to_id,
        summaries=None,
        watchlist_overview: Optional[List[Dict[str, Any]]] = None,
        watchlist_updated_at: Optional[str] = None,
    ) -> Dict[str, Any]:
        ai_blocks = _ai_blocks(ai_result)
        return {
            "version": 3,
            "generatedAt": now.strftime("%m-%d %H:%M"),
            "generatedAtIso": now.isoformat(),
            "reportMode": report_mode or "",
            "stats": self._build_stats(counts),
            "news": self._news_groups(new_titles, summaries),
            "hotlist": [
                self._stat_group(g, "platform", name_to_id, "hotlist", summaries)
                for g in (hotlist_groups or [])
            ],
            "rss": [
                self._stat_group(g, "rss", rss_name_to_id, "rss", summaries)
                for g in (rss_groups or [])
            ],
            "sources": self._sources(standalone_data),
            "aiBlocks": ai_blocks,
            "aiDiff": ai_diff,
            "aiGeneratedAt": ai_result.generated_at if isinstance(ai_result, PersistedAIAnalysis) else None,
            "aiPersisted": isinstance(ai_result, PersistedAIAnalysis),
            "counts": self._counts_payload(counts),
            # 长期观察清单概览（定制 G7）：缺失时为 null，不省略键
            "watchlistOverview": watchlist_overview or [],
            "watchlistUpdatedAt": watchlist_updated_at,
        }

    def _build_stats(self, counts: Dict[str, int]) -> List[Dict[str, Any]]:
        stats = [
            {"label": "热榜总量", "value": counts.get("hotlist_total", 0)},
            {"label": "热榜匹配", "value": counts.get("hotlist_matched", 0)},
            {"label": "RSS 匹配", "value": counts.get("rss_matched", 0)},
            {"label": "搜索匹配", "value": counts.get("search_matched", 0)},
        ]
        return stats

    def _counts_payload(self, counts: Dict[str, int]) -> Dict[str, int]:
        return {
            "hotlistTotal": counts.get("hotlist_total", 0),
            "hotlistMatched": counts.get("hotlist_matched", 0),
            "rssTotal": counts.get("rss_total", 0),
            "rssMatched": counts.get("rss_matched", 0),
            "searchTotal": counts.get("search_total", 0),
            "searchMatched": counts.get("search_matched", 0),
        }

    def _news_groups(
        self, new_titles: Optional[Dict], summaries: Optional[Dict[str, str]] = None
    ) -> List[Dict[str, Any]]:
        """new_titles: {source_id: {title: NewsItem|dict}} → 分组"""
        groups = []
        for source_id, titles in sorted((new_titles or {}).items()):
            items = []
            for title, item in titles.items():
                data = item.to_dict() if hasattr(item, "to_dict") else dict(item)
                data.setdefault("title", title)
                items.append(_stat_item(data, source_id, "hotlist", summaries))
            items.sort(key=lambda x: (x["rank"] is None, x["rank"] if x["rank"] is not None else 0))
            groups.append({
                "id": source_id,
                "name": "",
                "count": len(items),
                "items": items,
            })
        return groups

    def _stat_group(
        self, group: Dict[str, Any], id_kind: str, name_to_id: Dict[str, str],
        source_type: str, summaries: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """统计分组（keyword/platform/rss 统计结构）→ 契约分组"""
        group_name = group.get("word") or group.get("source_name") or ""
        group_id = name_to_id.get(group_name, group_name)
        items = [
            _stat_item(t, name_to_id.get(t.get("source_name", ""), ""), source_type, summaries)
            for t in (group.get("titles") or [])
        ]
        items.sort(key=lambda x: (x["rank"] is None, x["rank"] if x["rank"] is not None else 0))
        return {
            "id": group_id,
            "name": group_name,
            "count": len(items),
            "items": items,
        }

    def _sources(self, standalone_data: Optional[Dict]) -> Dict[str, Any]:
        """独立展示区 → sources（整榜全量，含置顶区数据）"""
        platforms = []
        for p in (standalone_data or {}).get("platforms", []):
            platforms.append({
                "id": p.get("id", ""),
                "name": p.get("name", ""),
                "count": len(p.get("items", [])),
                "items": [
                    _stat_item(t, p.get("id", ""), "hotlist")
                    for t in (p.get("items") or [])
                ],
            })
        rss_feeds = []
        for f in (standalone_data or {}).get("rss_feeds", []):
            rss_feeds.append({
                "id": f.get("id", ""),
                "name": f.get("name", ""),
                "count": len(f.get("items", [])),
                "items": [
                    _stat_item(t, f.get("id", ""), "rss")
                    for t in (f.get("items") or [])
                ],
            })
        return {"platforms": platforms, "rssFeeds": rss_feeds}

    # ------------------------------------------------------------------
    # 天级聚合
    # ------------------------------------------------------------------
    def _build_day(
        self, now, ai_result: Any, ai_diff: Optional[Dict[str, Any]], counts: Dict[str, int],
        summaries: Optional[Dict[str, str]] = None,
        fulltexts: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        date = now.strftime("%Y-%m-%d")

        # 既有 runs / fulltexts（当天文件已存在则续写）
        existing = self._get(f"days/{date}.json")
        runs: List[Dict[str, Any]] = []
        if isinstance(existing, dict):
            runs = list(existing.get("runs") or [])

        # 全文区块（定制 G5 §8.5）：仅进 days 文件，index 无全文；历史在前、本轮覆盖
        merged_fulltexts: Dict[str, Any] = {}
        if isinstance(existing, dict) and isinstance(existing.get("fulltexts"), dict):
            merged_fulltexts.update(existing["fulltexts"])
        for url, text in (fulltexts or {}).items():
            merged_fulltexts[url] = {"text": text}

        # 当天库内全量条目（union）
        merged_news: Dict[tuple, Dict[str, Any]] = {}
        try:
            news_data = self._storage.get_today_all_data(date)
        except Exception:
            news_data = None
        for source_id, items in ((news_data.items if news_data else {}) or {}).items():
            for item in items:
                data = item.to_dict() if hasattr(item, "to_dict") else dict(item)
                data.setdefault("source_name", "")
                key = (source_id, data.get("title", ""))
                if key not in merged_news:
                    merged_news[key] = _day_item(data, source_id, "hotlist", summaries)
                else:
                    kept = merged_news[key]
                    kept["rankTimeline"] = _merge_timeline(kept["rankTimeline"], data.get("rank_timeline"))
                    kept["trend"] = calculate_rank_trend(rank_timeline=kept["rankTimeline"] or None)
                    kept["count"] = max(kept.get("count") or 0, data.get("count") or 0)
        news_items = sorted(
            merged_news.values(),
            key=lambda x: (x["rank"] is None, x["rank"] if x["rank"] is not None else 0),
        )

        merged_rss: Dict[tuple, Dict[str, Any]] = {}
        try:
            rss_data = self._storage.get_rss_data(date)
        except Exception:
            rss_data = None
        for feed_id, items in ((rss_data.items if rss_data else {}) or {}).items():
            for item in items:
                data = item.to_dict() if hasattr(item, "to_dict") else dict(item)
                data.setdefault("source_name", "")
                key = (feed_id, data.get("url") or data.get("title", ""))
                if key not in merged_rss:
                    merged_rss[key] = _day_item(data, feed_id, "rss", summaries)
        rss_items = sorted(merged_rss.values(), key=lambda x: x.get("time") or "")

        run_time = now.strftime("%H:%M")
        runs = [r for r in runs if r.get("time") != run_time]
        # 回载的持久化分析不写入 run 历史（该轮并未真正执行分析，index.json 已单独标注）
        run_is_persisted = isinstance(ai_result, PersistedAIAnalysis)
        runs.append({
            "time": run_time,
            "counts": self._counts_payload(counts),
            "aiBlocks": [] if run_is_persisted else _ai_blocks(ai_result),
            "aiDiff": None if run_is_persisted else ai_diff,
        })
        runs.sort(key=lambda r: r.get("time", ""))

        return {
            "date": date,
            "updatedAtIso": now.isoformat(),
            "runs": runs,
            "countCurve": [
                {
                    "time": r.get("time", ""),
                    "total": (r.get("counts") or {}).get("hotlistTotal", 0),
                    "matched": (r.get("counts") or {}).get("hotlistMatched", 0),
                }
                for r in runs
            ],
            "news": news_items,
            "rss": rss_items,
            "fulltexts": merged_fulltexts,
            "newsCount": len(news_items),
            "rssCount": len(rss_items),
            "aiRuns": len(runs),
        }

    def _update_days_index(self, now, day: Dict[str, Any]) -> None:
        index = self._get(DAYS_INDEX_FILENAME)
        rows = list(index.get("days") or []) if isinstance(index, dict) else []
        date = day.get("date", "")
        row = {
            "date": date,
            "newsCount": day.get("newsCount", 0),
            "rssCount": day.get("rssCount", 0),
            "aiRuns": day.get("aiRuns", 0),
            "matched": (day.get("runs") or [{}])[-1].get("counts", {}).get("hotlistMatched", 0)
            if day.get("runs") else 0,
        }
        rows = [r for r in rows if r.get("date") != date]
        rows.append(row)
        rows.sort(key=lambda r: r.get("date", ""))
        self._put(DAYS_INDEX_FILENAME, {"version": 3, "days": rows})

    # ------------------------------------------------------------------
    # 存储委托
    # ------------------------------------------------------------------
    def _put(self, key: str, payload: Dict[str, Any]) -> None:
        content = json.dumps(payload, ensure_ascii=False, indent=2)
        self._storage.save_json_report(key, content)

    def _get(self, key: str) -> Optional[Dict[str, Any]]:
        """读取已导出的契约文件并解析（仅支持读取的后端可用，用于增量续写）"""
        reader = getattr(self._storage, "load_json_report", None)
        if reader is None:
            return None
        try:
            content = reader(key)
            if not content:
                return None
            data = json.loads(content)
            return data if isinstance(data, dict) else None
        except Exception:
            return None
