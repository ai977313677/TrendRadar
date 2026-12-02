"""定制 G2：逐源参与策略（source_policy）单测。"""

import unittest

from trendradar.core.loader import _load_source_policy_config
from trendradar.core.source_policy import SourcePolicy


def make_policy():
    return SourcePolicy.from_config(
        {
            "platforms": [
                {"id": "baidu", "name": "百度热搜", "display": "main"},
                {"id": "tieba", "name": "贴吧", "display": "hidden", "filter": True, "analysis": False},
                {"id": "douyin", "name": "抖音", "display": "pinned", "filter": True, "analysis": True},
                {"id": "weibo", "name": "微博", "display": "both"},
                {"id": "zhihu", "name": "知乎", "filter": False},
            ],
            "rss": [
                {"id": "hacker-news", "name": "Hacker News", "analysis": False},
            ],
        }
    )


class SourcePolicyTests(unittest.TestCase):
    def test_unconfigured_policy_allows_everything(self):
        policy = SourcePolicy.from_config({})
        self.assertFalse(policy.is_configured())
        self.assertTrue(policy.in_filter("platform", "any"))
        self.assertTrue(policy.in_analysis("rss", "any"))
        self.assertTrue(policy.in_main("platform", "any"))
        self.assertFalse(policy.is_pinned("platform", "any"))

    def test_filter_participation(self):
        policy = make_policy()
        self.assertTrue(policy.in_filter("platform", "baidu"))
        self.assertTrue(policy.in_filter("platform", "tieba"))
        self.assertFalse(policy.in_filter("platform", "zhihu"))  # filter=false
        self.assertTrue(policy.in_filter("rss", "hacker-news"))

    def test_analysis_participation(self):
        policy = make_policy()
        self.assertTrue(policy.in_analysis("platform", "baidu"))
        self.assertFalse(policy.in_analysis("platform", "tieba"))
        self.assertFalse(policy.in_analysis("rss", "hacker-news"))

    def test_main_display(self):
        policy = make_policy()
        self.assertTrue(policy.in_main("platform", "baidu"))   # main
        self.assertFalse(policy.in_main("platform", "tieba"))  # hidden
        self.assertFalse(policy.in_main("platform", "douyin"))  # pinned
        self.assertTrue(policy.in_main("platform", "weibo"))   # both
        self.assertTrue(policy.in_main("platform", "zhihu"))   # 未写 display 默认 main

    def test_pinned(self):
        policy = make_policy()
        self.assertFalse(policy.is_pinned("platform", "baidu"))
        self.assertTrue(policy.is_pinned("platform", "douyin"))
        self.assertTrue(policy.is_pinned("platform", "weibo"))

    def test_invalid_display_falls_back_to_main(self):
        policy = SourcePolicy.from_config(
            {"platforms": [{"id": "x", "display": "weird"}]}
        )
        self.assertTrue(policy.in_main("platform", "x"))
        self.assertFalse(policy.is_pinned("platform", "x"))

    def test_list_helpers(self):
        policy = make_policy()
        ids = ["baidu", "tieba", "douyin", "weibo", "zhihu"]
        self.assertEqual(policy.filter_ids("platform", ids), ["baidu", "tieba", "douyin", "weibo"])
        self.assertEqual(policy.pinned_ids("platform", ids), ["douyin", "weibo"])


class LoaderNormalizationTests(unittest.TestCase):
    def test_load_source_policy_normalizes_and_dedupes(self):
        config = _load_source_policy_config(
            {
                "source_policy": {
                    "platforms": [
                        {"id": "baidu", "name": "百度", "display": "PINNED", "analysis": False},
                        {"id": "baidu", "name": "重复", "display": "hidden"},
                        {"name": "无 id 条目应被跳过"},
                    ],
                    "rss": [{"id": "hacker-news"}],
                }
            }
        )
        self.assertEqual(len(config["platforms"]), 1)
        entry = config["platforms"][0]
        self.assertEqual(entry["id"], "baidu")
        self.assertEqual(entry["display"], "pinned")  # 大小写归一
        self.assertTrue(entry["filter"])
        self.assertFalse(entry["analysis"])
        self.assertEqual(config["rss"][0]["id"], "hacker-news")

    def test_load_source_policy_empty(self):
        self.assertEqual(_load_source_policy_config({}), {})
        self.assertEqual(_load_source_policy_config({"source_policy": {"platforms": []}}), {})


if __name__ == "__main__":
    unittest.main()
