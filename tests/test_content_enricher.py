# coding=utf-8
"""
双层摘要单测（定制 G5，§8.9）

覆盖：
- select_pool 池选取（Top-K、count 降序、rank 升序、URL 去重）
- 缓存命中不重抓（不调 ArticleReader、不调 AI）
- 降级链（抓取失败/抓取器不可用 → 该条摘要为空，不中断）
- 截断（fulltext ≤ max_chars、summary ≤ summary_max_chars）与缓存落库
- prompt 组装（含标题与正文）
- 配置门（enrich.enabled 默认 false、roles.enrich 未绑定则整体关闭）
- 分析行注入（analyzer 热榜/RSS 行追加"摘要："行，enrich 优先、feed 兜底）
- JSON 契约（条目级 summary 注入、days 文件 fulltexts 区块、index 无全文）
"""

import contextlib
import io
import json
import unittest
from datetime import datetime
from unittest.mock import patch

from trendradar.ai.content_enricher import ContentEnricher, select_pool
from trendradar.core.loader import _load_enrich_config


class StubClient:
    """AIClient 替身：记录调用并返回固定摘要"""

    calls = []

    def __init__(self, config):
        self.model = config.get("MODEL", "stub/cheap")
        self.api_key = config.get("API_KEY", "sk-stub")

    def chat(self, messages, **kwargs):
        StubClient.calls.append(messages[0]["content"])
        return "这是AI生成的短摘要，描述了文章的核心观点。"


class FakeReader:
    """ArticleReader 替身：返回预置结果，记录抓取"""

    def __init__(self, results=None, unavailable=False):
        self.results = results or {}
        self.unavailable = unavailable
        self.reads = []

    def read_article(self, url, timeout=30, provider="auto"):
        self.reads.append(url)
        if self.unavailable:
            raise RuntimeError("reader unavailable")
        return self.results.get(url, {"success": False, "error": {"message": "无预置结果"}})


class FakeStorage:
    """存储替身：文章缓存内存实现"""

    def __init__(self, cache=None):
        self.cache = dict(cache or {})
        self.saved = []

    def get_article_content(self, url):
        return self.cache.get(url)

    def save_article_content(self, url, title, summary, fulltext, model=""):
        self.saved.append((url, title, summary, fulltext, model))
        self.cache[url] = {
            "title": title, "summary": summary, "fulltext": fulltext, "model": model,
        }
        return True


def _group(titles):
    return {"word": "测试词", "titles": titles}


def _title(url="http://example.com/a", count=5, ranks=(1,), **overrides):
    data = {"title": "标题A", "url": url, "count": count, "ranks": list(ranks)}
    data.update(overrides)
    return data


def _reader_result(content="正文内容", title="抓取到的标题"):
    return {"success": True, "data": {"url": "x", "title": title, "content": content}}


def _enricher(storage=None, reader=None, **config_overrides):
    cfg = {
        "ENABLED": True, "ROLE_BOUND": True,
        "TOP_K": 12, "MAX_CHARS": 1500, "SUMMARY_MAX_CHARS": 120,
    }
    cfg.update(config_overrides)
    with patch("trendradar.ai.content_enricher.AIClient", StubClient):
        return ContentEnricher(
            ai_config={"MODEL": "deepseek/deepseek-chat", "API_KEY": "sk-test"},
            enrich_config=cfg,
            storage_manager=storage or FakeStorage(),
            get_time_func=lambda: datetime(2026, 12, 2, 12, 0),
            reader=reader,
        )


class SelectPoolTests(unittest.TestCase):
    """池选取"""

    def test_topk_count_desc_and_dedupe(self):
        groups = [
            _group([_title("http://a", count=1), _title("http://b", count=9, ranks=(3,))]),
            _group([_title("http://c", count=9, ranks=(1,)), _title("http://a", count=2)]),
            _group([_title("", count=9)]),  # 无 url 不入池
        ]
        pool = select_pool([groups], top_k=2)
        urls = [t["url"] for t in pool]
        self.assertEqual(urls, ["http://c", "http://b"])  # count 同为 9 时 rank 升序；a 去重
        self.assertEqual(len(pool), 2)

    def test_topk_zero_returns_empty(self):
        self.assertEqual(select_pool([[_group([_title()])]], top_k=0), [])


class EnricherTests(unittest.TestCase):
    """缓存/降级/截断/prompt"""

    def setUp(self):
        StubClient.calls = []

    def test_cache_hit_skips_fetch_and_ai(self):
        storage = FakeStorage(cache={
            "http://a": {"title": "旧标题", "summary": "缓存摘要", "fulltext": "缓存全文", "model": "old"},
        })
        reader = FakeReader(results={"http://a": _reader_result()})
        enricher = _enricher(storage=storage, reader=reader, TOP_K=1)

        with patch("trendradar.ai.content_enricher.AIClient", StubClient):
            summaries, fulltexts = enricher.enrich_pool([[_group([_title("http://a")])]])

        self.assertEqual(reader.reads, [])          # 不重抓
        self.assertEqual(StubClient.calls, [])      # 不调 AI
        self.assertEqual(summaries, {"http://a": "缓存摘要"})
        self.assertEqual(fulltexts, {"http://a": "缓存全文"})
        self.assertEqual(storage.saved, [])         # 不重复落库

    def test_fetch_failure_degrades(self):
        reader = FakeReader(results={
            "http://a": {"success": False, "error": {"message": "反爬拦截"}},
        })
        enricher = _enricher(reader=reader)

        with patch("trendradar.ai.content_enricher.AIClient", StubClient):
            summaries, fulltexts = enricher.enrich_pool([[_group([_title("http://a")])]])

        self.assertEqual(summaries, {})             # 该条摘要为空（分析器回退标题行）
        self.assertEqual(fulltexts, {})
        self.assertEqual(StubClient.calls, [])      # 抓取失败不调 AI
        self.assertEqual(enricher.storage.saved, [])

    def test_reader_unavailable_degrades(self):
        enricher = _enricher(reader=FakeReader(unavailable=True))
        with patch("trendradar.ai.content_enricher.AIClient", StubClient):
            summaries, fulltexts = enricher.enrich_pool([[_group([_title()])]])
        self.assertEqual((summaries, fulltexts), ({}, {}))

    def test_clip_and_cache_saved(self):
        long_content = "全" * 500
        reader = FakeReader(results={"http://a": _reader_result(content=long_content)})
        enricher = _enricher(reader=reader, MAX_CHARS=100, SUMMARY_MAX_CHARS=20)

        with patch("trendradar.ai.content_enricher.AIClient", StubClient):
            summaries, fulltexts = enricher.enrich_pool([[_group([_title("http://a")])]])

        self.assertTrue(fulltexts["http://a"].startswith("全" * 100))
        self.assertTrue(fulltexts["http://a"].endswith("..."))
        self.assertLessEqual(len(summaries["http://a"]), 23)  # 20 + "..."
        url, title, summary, fulltext, model = enricher.storage.saved[0]
        self.assertEqual(url, "http://a")
        self.assertEqual(title, "抓取到的标题")       # 用抓取页标题落缓存
        self.assertEqual(model, "deepseek/deepseek-chat")  # client.model 取自解析后的档案
        # 二次运行直接命中缓存
        with patch("trendradar.ai.content_enricher.AIClient", StubClient):
            s2, f2 = enricher.enrich_pool([[_group([_title("http://a")])]])
        self.assertEqual(s2, summaries)
        self.assertEqual(len(StubClient.calls), 1)  # AI 只调了一次

    def test_build_summary_prompt(self):
        enricher = _enricher()
        prompt = enricher.build_summary_prompt("文章标题", "正文片段")
        self.assertIn("文章标题", prompt)
        self.assertIn("正文片段", prompt)
        self.assertIn("120", prompt)  # summary_max_chars 出现在字数要求中


class GateConfigTests(unittest.TestCase):
    """配置门：默认关闭；enrich.enabled 或 roles.enrich 缺任一则整体关闭"""

    def test_defaults_closed(self):
        cfg = _load_enrich_config({})
        self.assertFalse(cfg["ENABLED"])
        self.assertFalse(cfg["ROLE_BOUND"])
        self.assertEqual(cfg["TOP_K"], 12)
        self.assertEqual(cfg["MAX_CHARS"], 1500)
        self.assertEqual(cfg["SUMMARY_MAX_CHARS"], 120)

    def test_enabled_without_role_bound_stays_closed(self):
        cfg = _load_enrich_config({"ai": {"enrich": {"enabled": True}}})
        self.assertTrue(cfg["ENABLED"])
        self.assertFalse(cfg["ROLE_BOUND"])  # roles.enrich 未绑定 → 整体关闭

    def test_open_when_enabled_and_role_bound(self):
        cfg = _load_enrich_config({"ai": {
            "enrich": {"enabled": True, "top_k": 5},
            "roles": {"enrich": "cheap"},
        }})
        self.assertTrue(cfg["ENABLED"])
        self.assertTrue(cfg["ROLE_BOUND"])
        self.assertEqual(cfg["TOP_K"], 5)

    def test_env_override(self):
        with patch.dict("os.environ", {"AI_ENRICH_ENABLED": "true"}):
            cfg = _load_enrich_config({})
        self.assertTrue(cfg["ENABLED"])


class AnalyzerLineTests(unittest.TestCase):
    """分析行注入：enrich 优先、feed 兜底"""

    def _analyzer(self):
        from trendradar.ai.analyzer import AIAnalyzer
        return AIAnalyzer(
            ai_config={"MODEL": "deepseek/deepseek-chat", "API_KEY": "sk-test"},
            analysis_config={"MAX_NEWS_FOR_ANALYSIS": 50},
            get_time_func=lambda: datetime(2026, 12, 2, 12, 0),
        )

    def test_hotlist_row_gets_enrich_summary(self):
        analyzer = self._analyzer()
        prepared = analyzer._prepare_news_content(
            [_group([_title(count=1, ranks=(1,))])],
            enrich_summaries={"http://example.com/a": "热榜摘要内容"},
        )
        self.assertIn("  摘要：热榜摘要内容", prepared.news_content)

    def test_rss_row_enrich_first_feed_fallback(self):
        analyzer = self._analyzer()
        rss_groups = [
            _group([
                _title("http://with-enrich", count=1),
                _title("http://feed-only", count=1, summary="feed原生摘要"),
            ]),
        ]
        prepared = analyzer._prepare_news_content(
            [],
            rss_stats=rss_groups,
            enrich_summaries={"http://with-enrich": "enrich摘要"},
        )
        self.assertIn("  摘要：enrich摘要", prepared.rss_content)
        self.assertIn("  摘要：feed原生摘要", prepared.rss_content)


class ExporterContractTests(unittest.TestCase):
    """JSON 契约：summary 注入、fulltexts 区块、index 无全文"""

    def _exporter(self, files=None):
        from tests.test_json_exporter import FakeStorage as ExportFakeStorage
        from trendradar.report.json_exporter import JsonExporter
        storage = ExportFakeStorage(files=files)
        return JsonExporter(storage), storage

    def test_summary_injection_and_fulltexts_block(self):
        exporter, storage = self._exporter()
        now = datetime(2026, 12, 2, 12, 30)
        rss_groups = [_group([_title("http://a", count=3, summary="feed摘要")])]

        exporter.export(
            now=now, report_mode="current",
            hotlist_groups=[],
            rss_groups=rss_groups,
            counts={"hotlist_total": 0, "hotlist_matched": 0, "rss_total": 1, "rss_matched": 1,
                    "search_total": 0, "search_matched": 0},
            summaries={"http://a": "enrich摘要"},
            fulltexts={"http://a": "全文内容"},
        )

        index = json.loads(storage.files["index.json"])
        self.assertEqual(index["rss"][0]["items"][0]["summary"], "enrich摘要")  # enrich 优先
        self.assertNotIn("fulltexts", index)                                     # index 无全文

        day = json.loads(storage.files["days/2026-12-02.json"])
        self.assertEqual(day["fulltexts"]["http://a"]["text"], "全文内容")

    def test_fulltexts_accumulate_across_runs(self):
        exporter, storage = self._exporter()
        t1 = datetime(2026, 12, 2, 8, 30)
        t2 = datetime(2026, 12, 2, 20, 30)
        counts = {"hotlist_total": 0, "hotlist_matched": 0, "rss_total": 0, "rss_matched": 0,
                  "search_total": 0, "search_matched": 0}
        exporter.export(now=t1, report_mode="current", rss_groups=[],
                        counts=counts, fulltexts={"http://a": "旧全文"})
        exporter.export(now=t2, report_mode="current", rss_groups=[],
                        counts=counts, fulltexts={"http://b": "新全文"})

        day = json.loads(storage.files["days/2026-12-02.json"])
        self.assertEqual(day["fulltexts"]["http://a"]["text"], "旧全文")  # 历史保留
        self.assertEqual(day["fulltexts"]["http://b"]["text"], "新全文")
        self.assertEqual(len(day["runs"]), 2)


if __name__ == "__main__":
    unittest.main()
