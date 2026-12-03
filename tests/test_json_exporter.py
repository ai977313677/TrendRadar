# coding=utf-8
"""
静态 JSON 导出器单测（定制 G3）

覆盖：
- _stat_item / _day_item 契约字段映射（camelCase、缺失值 null）
- _ai_blocks 区块提取（success 门控、空内容跳过）
- _merge_timeline 时间线合并
- JsonExporter.export 全链路（index/天级聚合/days 索引 + 增量续写 runs）
"""

import json
import unittest
from datetime import datetime
from types import SimpleNamespace

from trendradar.report.json_exporter import (
    INDEX_FILENAME,
    DAYS_INDEX_FILENAME,
    JsonExporter,
    _ai_blocks,
    _day_item,
    _merge_timeline,
    _stat_item,
)
from trendradar.storage.base import NewsData, NewsItem, RSSData, RSSItem


def _sample_title_data(**overrides):
    """统计条目（count_word_frequency 的 title_data）样本"""
    data = {
        "title": "热点新闻",
        "url": "http://example.com",
        "source_name": "微博",
        "ranks": [2, 1],
        "rank_timeline": [{"time": "08:00", "rank": 2}, {"time": "09:00", "rank": 1}],
        "time_display": "09:00",
        "count": 5,
        "is_new": True,
        "first_time": "08:00",
        "last_time": "09:00",
        "relevance_score": 0.8,
        "summary": "一句话摘要",
    }
    data.update(overrides)
    return data


class FakeStorage:
    """假存储：内存保存 JSON 文件，返回固定的库内数据"""

    def __init__(self, files=None, news_data=None, rss_data=None):
        self.files = dict(files or {})
        self.news_data = news_data
        self.rss_data = rss_data

    def save_json_report(self, key, content):
        self.files[key] = content
        return f"fake://{key}"

    def load_json_report(self, key):
        return self.files.get(key)

    def get_today_all_data(self, date=None):
        return self.news_data

    def get_rss_data(self, date=None):
        return self.rss_data


class StatItemTests(unittest.TestCase):
    """_stat_item 契约映射"""

    def test_full_mapping(self):
        item = _stat_item(_sample_title_data(), "weibo", "hotlist")
        self.assertEqual(item["title"], "热点新闻")
        self.assertEqual(item["url"], "http://example.com")
        self.assertEqual(item["source"], "微博")
        self.assertEqual(item["rank"], 2)  # ranks[0]
        self.assertEqual(item["trend"], "up")  # 2→1 排名上升
        self.assertEqual(item["time"], "09:00")
        self.assertEqual(item["count"], 5)
        self.assertEqual(item["rankTimeline"], [{"time": "08:00", "rank": 2}, {"time": "09:00", "rank": 1}])
        self.assertEqual(item["rankSource"], "weibo")
        self.assertEqual(item["sourceId"], "weibo")
        self.assertEqual(item["sourceType"], "hotlist")
        self.assertTrue(item["isNew"])
        self.assertEqual(item["relevanceScore"], 0.8)
        self.assertEqual(item["summary"], "一句话摘要")
        self.assertEqual(item["firstSeenAt"], "08:00")
        self.assertEqual(item["lastSeenAt"], "09:00")
        self.assertEqual(item["appearCount"], 5)

    def test_time_fallback_for_news_item_dict(self):
        """NewsItem.to_dict 无 time_display/is_new，回退到 last_time"""
        news_item = NewsItem(
            title="标题A", source_id="weibo", source_name="微博",
            rank=1, url="http://a", crawl_time="09:30",
            ranks=[3, 1], first_time="08:00", last_time="09:00", count=3,
        )
        item = _stat_item(news_item.to_dict(), "weibo", "hotlist")
        self.assertEqual(item["time"], "09:00")
        self.assertIsNone(item["isNew"])
        self.assertEqual(item["rank"], 3)  # ranks[0]

    def test_missing_values_become_none(self):
        item = _stat_item({"title": "仅标题"}, "", "hotlist")
        self.assertEqual(item["title"], "仅标题")
        self.assertIsNone(item["url"])
        self.assertEqual(item["source"], "")
        self.assertIsNone(item["rank"])
        self.assertIsNone(item["trend"])
        self.assertIsNone(item["time"])
        self.assertIsNone(item["count"])
        self.assertIsNone(item["rankTimeline"])
        self.assertIsNone(item["sourceId"])
        self.assertIsNone(item["isNew"])
        self.assertIsNone(item["summary"])


class DayItemTests(unittest.TestCase):
    """_day_item 契约映射"""

    def test_hotlist_item(self):
        data = NewsItem(
            title="标题B", source_id="toutiao", source_name="头条",
            rank=1, url="http://b", ranks=[2, 1],
            first_time="08:00", last_time="09:30", count=2,
            rank_timeline=[{"time": "08:00", "rank": 2}, {"time": "09:30", "rank": 1}],
        ).to_dict()
        item = _day_item(data, "toutiao", "hotlist")
        self.assertEqual(item["rank"], 1)
        self.assertEqual(item["trend"], "up")
        self.assertEqual(item["time"], "09:30")
        self.assertEqual(item["sourceType"], "hotlist")
        self.assertIsNone(item["isNew"])
        self.assertIsNone(item["summary"])

    def test_rss_item_no_rank(self):
        data = RSSItem(
            title="文章", feed_id="hn", feed_name="Hacker News",
            url="http://c", published_at="2026-12-01T10:00:00Z",
            author="alice", crawl_time="09:00",
        ).to_dict()
        item = _day_item(data, "hn", "rss")
        self.assertIsNone(item["rank"])
        self.assertIsNone(item["trend"])
        self.assertEqual(item["sourceType"], "rss")
        self.assertEqual(item["rankSource"], "hn")


class AiBlocksTests(unittest.TestCase):
    """_ai_blocks 区块提取"""

    def test_none_and_failed(self):
        self.assertEqual(_ai_blocks(None), [])
        self.assertEqual(_ai_blocks(SimpleNamespace(success=False)), [])

    def test_success_blocks(self):
        result = SimpleNamespace(
            success=True,
            core_trends="趋势内容",
            sentiment_controversy="",  # 空内容应跳过
            signals="信号内容",
            rss_insights=None,
            search_insights="搜索内容",
            outlook_strategy="展望内容",
        )
        blocks = _ai_blocks(result)
        self.assertEqual(
            [b["title"] for b in blocks],
            ["核心趋势", "机会与信号", "搜索洞察", "展望与策略"],
        )
        self.assertEqual(blocks[0], {"title": "核心趋势", "content": "趋势内容"})


class MergeTimelineTests(unittest.TestCase):
    """_merge_timeline 时间线合并"""

    def test_merge_and_sort(self):
        base = [{"time": "09:00", "rank": 2}, {"time": "08:00", "rank": 3}]
        extra = [{"time": "09:00", "rank": 1}, {"time": "10:00", "rank": None}]
        merged = _merge_timeline(base, extra)
        self.assertEqual(merged, [
            {"time": "08:00", "rank": 3},
            {"time": "09:00", "rank": 1},  # 同时间点后者优先
            {"time": "10:00", "rank": None},  # 脱榜保留
        ])

    def test_empty(self):
        self.assertEqual(_merge_timeline(None, []), [])


class ExportTests(unittest.TestCase):
    """JsonExporter.export 全链路"""

    def _make_storage(self):
        # 用真实 NewsData，避免字段名写错（news vs items）而测试仍然通过
        news_data = NewsData(
            date="2026-12-02",
            crawl_time="09:00",
            items={
                "weibo": [
                    NewsItem(
                        title="热点新闻", source_id="weibo", source_name="微博",
                        rank=1, url="http://example.com", crawl_time="09:00",
                        ranks=[2, 1], first_time="08:00", last_time="09:00", count=5,
                        rank_timeline=[{"time": "08:00", "rank": 2}, {"time": "09:00", "rank": 1}],
                    ),
                ],
            },
        )
        rss_data = RSSData(
            date="2026-12-02",
            crawl_time="09:00",
            items={
                "hn": [
                    RSSItem(
                        title="文章C", feed_id="hn", feed_name="Hacker News",
                        url="http://c", published_at="2026-12-01T10:00:00Z",
                        author="alice", crawl_time="09:00", count=2,
                        first_time="09:00", last_time="09:00",
                    ),
                ],
            },
        )
        return FakeStorage(news_data=news_data, rss_data=rss_data)

    def _export(self, storage, now=None, ai_result=None):
        exporter = JsonExporter(storage)
        return exporter.export(
            now=now or datetime(2026, 12, 2, 9, 0),
            report_mode="daily",
            new_titles={"weibo": {"热点新闻": NewsItem(
                title="热点新闻", source_id="weibo", source_name="微博",
                rank=1, url="http://example.com", crawl_time="09:00",
                ranks=[1], first_time="08:00", last_time="09:00", count=1,
            )}},
            hotlist_groups=[{
                "word": "科技",
                "titles": [_sample_title_data()],
            }],
            rss_groups=[{
                "source_name": "Hacker News",
                "titles": [{
                    "title": "文章C", "url": "http://c", "source_name": "Hacker News",
                    "ranks": [], "rank_timeline": [],
                    "count": 2, "first_time": "09:00", "last_time": "09:00",
                }],
            }],
            standalone_data={
                "platforms": [{
                    "id": "weibo", "name": "微博",
                    "items": [{
                        "title": "热点新闻", "url": "http://example.com",
                        "mobileUrl": "http://m.example.com", "rank": 1,
                        "ranks": [1], "first_time": "08:00", "last_time": "09:00",
                        "count": 5, "rank_timeline": [{"time": "09:00", "rank": 1}],
                    }],
                }],
                "rss_feeds": [],
            },
            ai_result=ai_result,
            counts={
                "hotlist_total": 500, "hotlist_matched": 1,
                "rss_total": 30, "rss_matched": 1,
                "search_total": 10, "search_matched": 2,
            },
            name_to_id={"微博": "weibo"},
            rss_name_to_id={"Hacker News": "hn"},
        )

    def test_export_writes_all_files(self):
        storage = self._make_storage()
        result = self._export(storage)
        self.assertEqual(result, INDEX_FILENAME)

        # index.json + 天级文件 + 天级索引（按 v3.3 批注：半小时镜像快照取消）
        self.assertIn(INDEX_FILENAME, storage.files)
        self.assertIn("days/2026-12-02.json", storage.files)
        self.assertIn(DAYS_INDEX_FILENAME, storage.files)

        index = json.loads(storage.files[INDEX_FILENAME])
        self.assertEqual(index["version"], 3)
        self.assertEqual(index["reportMode"], "daily")
        for key in ("generatedAt", "generatedAtIso", "stats", "news",
                    "hotlist", "rss", "sources", "aiBlocks", "counts"):
            self.assertIn(key, index)

        # hotlist 分组：关键词名保留为 id（未命中 name_to_id）
        self.assertEqual(index["hotlist"][0]["id"], "科技")
        self.assertEqual(index["hotlist"][0]["name"], "科技")
        self.assertEqual(index["hotlist"][0]["items"][0]["sourceId"], "weibo")

        # rss 分组：feed 名 → id
        self.assertEqual(index["rss"][0]["id"], "hn")
        self.assertEqual(index["rss"][0]["items"][0]["rank"], None)

        # news 分组（new_titles）
        self.assertEqual(index["news"][0]["id"], "weibo")
        self.assertEqual(index["news"][0]["count"], 1)

        # sources 独立展示区
        self.assertEqual(index["sources"]["platforms"][0]["id"], "weibo")
        self.assertEqual(index["sources"]["platforms"][0]["count"], 1)

        # counts payload
        self.assertEqual(index["counts"]["hotlistTotal"], 500)
        self.assertEqual(index["counts"]["rssMatched"], 1)
        self.assertEqual(index["counts"]["searchMatched"], 2)
        self.assertNotIn("2026-12-02/09-00.json", storage.files)  # 快照已取消

    def test_day_file_and_index(self):
        storage = self._make_storage()
        self._export(storage)

        day = json.loads(storage.files["days/2026-12-02.json"])
        self.assertEqual(day["date"], "2026-12-02")
        self.assertEqual(day["newsCount"], 1)
        self.assertEqual(day["rssCount"], 1)
        self.assertEqual(day["aiRuns"], 1)
        self.assertEqual(len(day["runs"]), 1)
        self.assertEqual(day["runs"][0]["time"], "09:00")
        self.assertEqual(day["runs"][0]["counts"]["hotlistMatched"], 1)
        # countCurve 与 runs 对齐
        self.assertEqual(day["countCurve"][0]["total"], 500)
        # 天级 union 条目来自库
        self.assertEqual(day["news"][0]["sourceId"], "weibo")
        self.assertEqual(day["rss"][0]["rankSource"], "hn")

        days_index = json.loads(storage.files[DAYS_INDEX_FILENAME])
        self.assertEqual(days_index["version"], 3)
        self.assertEqual(len(days_index["days"]), 1)
        self.assertEqual(days_index["days"][0]["date"], "2026-12-02")
        self.assertEqual(days_index["days"][0]["newsCount"], 1)
        self.assertEqual(days_index["days"][0]["aiRuns"], 1)

    def test_incremental_runs_merge(self):
        """同天二次导出：runs 追加且按时间排序"""
        storage = self._make_storage()
        self._export(storage, now=datetime(2026, 12, 2, 9, 0))
        self._export(storage, now=datetime(2026, 12, 2, 12, 30))

        day = json.loads(storage.files["days/2026-12-02.json"])
        self.assertEqual([r["time"] for r in day["runs"]], ["09:00", "12:30"])
        self.assertEqual(day["aiRuns"], 2)
        self.assertEqual(len(day["countCurve"]), 2)

        days_index = json.loads(storage.files[DAYS_INDEX_FILENAME])
        self.assertEqual(len(days_index["days"]), 1)  # 同天不重复
        self.assertEqual(days_index["days"][0]["aiRuns"], 2)

    def test_same_time_overwrites_run(self):
        """同一 HH:MM 重复导出覆盖而非追加"""
        storage = self._make_storage()
        self._export(storage, now=datetime(2026, 12, 2, 9, 0))
        self._export(storage, now=datetime(2026, 12, 2, 9, 0))

        day = json.loads(storage.files["days/2026-12-02.json"])
        self.assertEqual(len(day["runs"]), 1)

    def test_load_failure_starts_fresh(self):
        """读取失败（load_json_report 抛异常）时 runs 从零开始且不中断导出"""
        storage = self._make_storage()

        def boom(key):
            raise RuntimeError("backend offline")

        storage.load_json_report = boom
        result = self._export(storage)
        self.assertEqual(result, INDEX_FILENAME)
        day = json.loads(storage.files["days/2026-12-02.json"])
        self.assertEqual(len(day["runs"]), 1)

    def test_ai_result_in_index_and_runs(self):
        storage = self._make_storage()
        ai_result = SimpleNamespace(
            success=True, core_trends="趋势", sentiment_controversy="情绪",
            signals="", rss_insights="RSS", search_insights="", outlook_strategy="展望",
        )
        self._export(storage, ai_result=ai_result)

        index = json.loads(storage.files[INDEX_FILENAME])
        self.assertEqual([b["title"] for b in index["aiBlocks"]], ["核心趋势", "情绪与争议", "RSS 洞察", "展望与策略"])

        day = json.loads(storage.files["days/2026-12-02.json"])
        self.assertEqual(len(day["runs"][0]["aiBlocks"]), 4)


if __name__ == "__main__":
    unittest.main()
