# coding=utf-8
"""定制 G4：AI 分析趋势对比（ai.ai_diff）单测。

覆盖 prev 轮次查找、JSON 提取容错、run_ai_diff 全流程（桩替 AIClient，不发请求）。
"""

import unittest
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch
from contextlib import redirect_stdout

from trendradar.ai.diff import (
    _extract_json,
    find_prev_ai_blocks,
    run_ai_diff,
)


class FindPrevAiBlocksTests(unittest.TestCase):
    def test_empty_runs(self):
        self.assertIsNone(find_prev_ai_blocks([]))
        self.assertIsNone(find_prev_ai_blocks(None))

    def test_picks_last_run_with_blocks(self):
        runs = [
            {"time": "08:30", "aiBlocks": []},
            {"time": "12:30", "aiBlocks": [{"title": "核心热点", "content": "内容B"}]},
            {"time": "20:30", "aiBlocks": [{"title": "核心热点", "content": "内容C"}]},
        ]
        prev = find_prev_ai_blocks(runs)
        self.assertEqual(prev["time"], "20:30")
        self.assertEqual(prev["aiBlocks"][0]["content"], "内容C")

    def test_skips_runs_without_blocks(self):
        runs = [
            {"time": "08:30"},
            {"time": "12:30", "aiBlocks": [{"title": "A", "content": "B"}]},
        ]
        self.assertEqual(find_prev_ai_blocks(runs)["time"], "12:30")


class ExtractJsonTests(unittest.TestCase):
    def test_plain_json(self):
        data = _extract_json('{"hasChange": true, "changes": []}')
        self.assertEqual(data, {"hasChange": True, "changes": []})

    def test_fenced_json(self):
        text = "```json\n{\"hasChange\": false}\n```"
        self.assertEqual(_extract_json(text), {"hasChange": False})

    def test_json_with_prose(self):
        text = '对比结果如下：\n{"hasChange": true, "changes": [{"aspect": "a", "change": "b"}]}'
        data = _extract_json(text)
        self.assertEqual(len(data["changes"]), 1)

    def test_invalid_returns_none(self):
        self.assertIsNone(_extract_json("不是 JSON"))
        self.assertIsNone(_extract_json(""))
        self.assertIsNone(_extract_json('{"hasChange": true'))


class RunAiDiffTests(unittest.TestCase):
    """桩替 AIClient，验证解析与降级逻辑"""

    @staticmethod
    def _ai_result(**overrides):
        fields = {
            "core_trends": "本次核心趋势内容",
            "sentiment_controversy": "",
            "signals": "信号",
            "rss_insights": "",
            "search_insights": "",
            "outlook_strategy": "",
        }
        fields.update(overrides)
        return SimpleNamespace(**fields)

    def _run(self, response=None, client_exception=None, prev_blocks=None, ai_result=None):
        class StubClient:
            def __init__(self, config):
                pass

            def chat(self, messages):
                if client_exception:
                    raise client_exception
                assert "上一次分析结果" in messages[-1]["content"]
                assert "本次分析结果" in messages[-1]["content"]
                return response

        prev_blocks = prev_blocks if prev_blocks is not None else [
            {"title": "核心热点", "content": "上次内容"}
        ]
        with patch("trendradar.ai.diff.AIClient", StubClient):
            with redirect_stdout(StringIO()):
                return run_ai_diff(
                    {"MODEL": "m", "API_KEY": "k"},
                    prev_blocks,
                    ai_result or self._ai_result(),
                )

    def test_success(self):
        diff = self._run(response=(
            '{"hasChange": true, "changes": [{"aspect": "核心热点", "change": "新增话题X"}],'
            ' "summary": "出现新话题"}'
        ))
        self.assertTrue(diff["success"])
        self.assertTrue(diff["hasChange"])
        self.assertEqual(diff["changes"], [{"aspect": "核心热点", "change": "新增话题X"}])
        self.assertEqual(diff["summary"], "出现新话题")

    def test_unparseable_response_degrades(self):
        diff = self._run(response="模型随便说了点什么")
        self.assertFalse(diff["success"])
        self.assertEqual(diff["changes"], [])

    def test_client_exception_degrades(self):
        diff = self._run(client_exception=RuntimeError("api down"))
        self.assertFalse(diff["success"])

    def test_changes_not_list_normalizes(self):
        diff = self._run(response='{"hasChange": true, "changes": "oops"}')
        self.assertTrue(diff["success"])
        self.assertEqual(diff["changes"], [])

    def test_no_change(self):
        diff = self._run(response='{"hasChange": false, "changes": [], "summary": "无实质变化"}')
        self.assertTrue(diff["success"])
        self.assertFalse(diff["hasChange"])

    def test_empty_prev_blocks_fails_fast(self):
        diff = self._run(prev_blocks=[])
        self.assertFalse(diff["success"])

    def test_empty_current_fails_fast(self):
        result = self._ai_result(core_trends="", signals="")
        diff = self._run(ai_result=result)
        self.assertFalse(diff["success"])


if __name__ == "__main__":
    unittest.main()
