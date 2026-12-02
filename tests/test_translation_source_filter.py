# coding=utf-8
"""按源翻译白名单（定制）单元测试"""

import unittest

from trendradar.notification.dispatcher import NotificationDispatcher
from trendradar.ai.translator import BatchTranslationResult, TranslationResult


class StubTranslator:
    """记录待翻译文本的假翻译器（不调用 AI）"""

    def __init__(self, scope):
        self.enabled = True
        self.target_language = "中文"
        self.scope = scope
        self.calls = []

    def translate_batch(self, texts):
        self.calls.append(list(texts))
        result = BatchTranslationResult(total_count=len(texts))
        for t in texts:
            result.results.append(TranslationResult(
                original_text=t,
                translated_text=f"译:{t}",
                success=True,
            ))
        result.success_count = len(texts)
        result.total_count = len(texts)
        return result


def _config(translate_sources=None, rss_feeds=None, platforms=None, scope=None):
    trans = {
        "ENABLED": True,
        "SCOPE": scope or {"HOTLIST": False, "RSS": True, "WEB_SEARCH": False, "STANDALONE": False},
        "BATCH_SIZE": 100,
        "BATCH_INTERVAL": 0,
    }
    if translate_sources is not None:
        trans["TRANSLATE_SOURCES"] = translate_sources
    return {
        "AI_TRANSLATION": trans,
        "RSS": {"FEEDS": rss_feeds or []},
        "PLATFORMS": platforms or [],
        "DEBUG": False,
    }


class TestTranslationSourceFilter(unittest.TestCase):
    def test_empty_whitelist_means_no_restriction(self):
        d = NotificationDispatcher(_config(translate_sources=[]), lambda: None, lambda x: x)
        self.assertIsNone(d._translation_source_filter())

    def test_missing_whitelist_means_no_restriction(self):
        d = NotificationDispatcher(_config(translate_sources=None), lambda: None, lambda x: x)
        self.assertIsNone(d._translation_source_filter())

    def test_whitelist_resolves_id_and_name(self):
        cfg = _config(
            translate_sources=["hacker-news"],
            rss_feeds=[
                {"id": "hacker-news", "name": "Hacker News"},
                {"id": "36kr-rss", "name": "36氪"},
            ],
        )
        allowed = NotificationDispatcher(cfg, lambda: None, lambda x: x)._translation_source_filter()
        self.assertIn("hacker-news", allowed)
        self.assertIn("Hacker News", allowed)
        self.assertNotIn("36kr-rss", allowed)
        self.assertNotIn("36氪", allowed)

    def test_whitelist_by_name(self):
        cfg = _config(
            translate_sources=["Hacker News"],
            rss_feeds=[{"id": "hacker-news", "name": "Hacker News"}],
        )
        allowed = NotificationDispatcher(cfg, lambda: None, lambda x: x)._translation_source_filter()
        self.assertIn("hacker-news", allowed)
        self.assertIn("Hacker News", allowed)

    def test_translate_content_only_whitelisted_source(self):
        cfg = _config(
            translate_sources=["hacker-news"],
            rss_feeds=[
                {"id": "hacker-news", "name": "Hacker News"},
                {"id": "36kr-rss", "name": "36氪"},
            ],
        )
        translator = StubTranslator(cfg["AI_TRANSLATION"]["SCOPE"])
        d = NotificationDispatcher(cfg, lambda: None, lambda x: x, translator=translator)
        rss_items = [{
            "word": "全部",
            "count": 2,
            "titles": [
                {"title": "Hello World", "source_name": "Hacker News"},
                {"title": "中文标题", "source_name": "36氪"},
            ],
        }]
        _, out_rss, _, _ = d.translate_content(
            report_data={"stats": [], "new_titles": []},
            rss_items=rss_items,
            display_regions={"RSS": True, "STANDALONE": True, "NEW_ITEMS": True},
        )
        self.assertEqual(translator.calls, [["Hello World"]])
        self.assertEqual(out_rss[0]["titles"][0]["title"], "译:Hello World")
        self.assertEqual(out_rss[0]["titles"][1]["title"], "中文标题")

    def test_translate_content_all_sources_when_unset(self):
        cfg = _config(translate_sources=[])
        translator = StubTranslator(cfg["AI_TRANSLATION"]["SCOPE"])
        d = NotificationDispatcher(cfg, lambda: None, lambda x: x, translator=translator)
        rss_items = [{
            "word": "全部",
            "count": 2,
            "titles": [
                {"title": "Hello World", "source_name": "Hacker News"},
                {"title": "中文标题", "source_name": "36氪"},
            ],
        }]
        _, out_rss, _, _ = d.translate_content(
            report_data={"stats": [], "new_titles": []},
            rss_items=rss_items,
            display_regions={"RSS": True, "STANDALONE": True, "NEW_ITEMS": True},
        )
        self.assertEqual(translator.calls, [["Hello World", "中文标题"]])
        self.assertEqual(out_rss[0]["titles"][1]["title"], "译:中文标题")

    def test_standalone_platforms_filtered(self):
        cfg = _config(
            translate_sources=["zhihu"],
            platforms=[{"id": "zhihu", "name": "知乎"}, {"id": "weibo", "name": "微博"}],
            scope={"HOTLIST": False, "RSS": False, "WEB_SEARCH": False, "STANDALONE": True},
        )
        translator = StubTranslator(cfg["AI_TRANSLATION"]["SCOPE"])
        d = NotificationDispatcher(cfg, lambda: None, lambda x: x, translator=translator)
        standalone_data = {
            "platforms": [
                {"id": "zhihu", "name": "知乎", "items": [{"title": "知乎问题"}]},
                {"id": "weibo", "name": "微博", "items": [{"title": "微博热搜"}]},
            ],
            "rss_feeds": [
                {"id": "hacker-news", "name": "Hacker News", "items": [{"title": "Hi"}]},
            ],
        }
        _, _, _, out_standalone = d.translate_content(
            report_data={"stats": [], "new_titles": []},
            standalone_data=standalone_data,
            display_regions={"RSS": False, "STANDALONE": True, "NEW_ITEMS": True},
        )
        self.assertEqual(translator.calls, [["知乎问题"]])
        self.assertEqual(out_standalone["platforms"][0]["items"][0]["title"], "译:知乎问题")
        self.assertEqual(out_standalone["platforms"][1]["items"][0]["title"], "微博热搜")
        self.assertEqual(out_standalone["rss_feeds"][0]["items"][0]["title"], "Hi")


if __name__ == "__main__":
    unittest.main()
