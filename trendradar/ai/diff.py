# coding=utf-8
"""
AI 分析趋势对比（定制 G4，§7.4）

将本次 AI 分析结果与当天上一次分析的 aiBlocks 对比，
产出结构化 diff（hasChange / changes / summary），
随本轮 aiBlocks 一起写入 index.json 与 days/{date}.json。

仅现算不落库：上一次分析结果直接读当天天级文件（storage.load_json_report）。
"""

import json
import re
from typing import Any, Dict, List, Optional

from trendradar.ai.client import AIClient


# 对比覆盖的分析板块（与 AIAnalysisResult 的文本板块一一对应）
_DIFF_ASPECTS = (
    ("core_trends", "核心热点"),
    ("sentiment_controversy", "舆论风向"),
    ("signals", "异动信号"),
    ("rss_insights", "RSS 洞察"),
    ("search_insights", "搜索洞察"),
    ("outlook_strategy", "研判策略"),
)

# 送入提示词的单板块内容上限（字符）
_BLOCK_CLIP = 1200


def find_prev_ai_blocks(runs: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """从天级 runs 数组中找最近一次带 aiBlocks 的轮次。

    Args:
        runs: days/{date}.json 的 runs 数组（按时间升序）

    Returns:
        {"time": ..., "aiBlocks": [{"title": ..., "content": ...}]}，
        找不到返回 None
    """
    if not runs:
        return None
    for run in reversed(runs):
        blocks = run.get("aiBlocks") or []
        if blocks:
            return {"time": run.get("time", ""), "aiBlocks": list(blocks)}
    return None


def _format_blocks(blocks: List[Dict[str, Any]]) -> str:
    """把 aiBlocks 格式化为提示词文本"""
    parts = []
    for block in blocks:
        title = block.get("title", "")
        content = str(block.get("content", ""))[:_BLOCK_CLIP]
        parts.append(f"【{title}】\n{content}")
    return "\n\n".join(parts)


def _format_current(result: Any) -> str:
    """把本次 AIAnalysisResult 格式化为提示词文本"""
    parts = []
    for attr, label in _DIFF_ASPECTS:
        content = str(getattr(result, attr, "") or "")[:_BLOCK_CLIP]
        if content:
            parts.append(f"【{label}】\n{content}")
    return "\n\n".join(parts)


def _extract_json(text: str) -> Optional[Dict[str, Any]]:
    """从模型输出中提取 JSON 对象（容忍 ```json 围栏与前后说明文字）"""
    if not text:
        return None
    text = text.strip()
    # 去掉 markdown 围栏
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fence:
        text = fence.group(1).strip()

    candidates = [text]
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start:end + 1])

    for candidate in candidates:
        try:
            data = json.loads(candidate)
            if isinstance(data, dict):
                return data
        except (ValueError, TypeError):
            continue
    return None


def _build_prompt(prev_text: str, current_text: str) -> List[Dict[str, str]]:
    """构建对比提示词"""
    system = (
        "你是一位舆情分析助手。任务：对比同一话题在同一天两次 AI 分析的结论差异。\n"
        "输出严格的 JSON 对象（不要输出任何其他文字、不要用 markdown 围栏），格式：\n"
        '{"hasChange": true/false, "changes": [{"aspect": "板块名", "change": "变化描述"}], '
        '"summary": "一句话总结本次相对上次的主要变化"}\n'
        "规则：\n"
        "1. aspect 使用输入中【】内的板块名；\n"
        "2. 只描述实质变化（新增话题、热度显著升降、结论转向），措辞变化不算；\n"
        "3. 若无实质变化，hasChange 为 false，changes 为空数组；\n"
        "4. summary 控制在 100 字以内。"
    )
    user = f"上一次分析结果：\n{prev_text}\n\n本次分析结果：\n{current_text}"
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def run_ai_diff(
    ai_config: Dict[str, Any],
    prev_blocks: List[Dict[str, Any]],
    ai_result: Any,
) -> Dict[str, Any]:
    """执行两次分析结果的对比。

    Args:
        ai_config: 经 _resolve_ai_config 解析的 diff 角色配置（大写键）
        prev_blocks: 上一次分析的 aiBlocks（[{"title": ..., "content": ...}]）
        ai_result: 本次 AIAnalysisResult

    Returns:
        {"success": bool, "comparedWith": str, "hasChange": bool,
         "changes": [...], "summary": str}
        失败时 success=False，其余字段给安全默认值，不抛异常。
    """
    fail = {
        "success": False,
        "comparedWith": "",
        "hasChange": False,
        "changes": [],
        "summary": "",
    }

    prev_text = _format_blocks(prev_blocks)
    current_text = _format_current(ai_result)
    if not prev_text or not current_text:
        return fail

    try:
        client = AIClient(ai_config)
        response = client.chat(_build_prompt(prev_text, current_text), stage="ai_diff")
        data = _extract_json(response)
        if data is None:
            print("[AI 趋势对比] 模型输出无法解析为 JSON，跳过 diff")
            return fail

        changes = data.get("changes")
        if not isinstance(changes, list):
            changes = []
        changes = [
            {"aspect": str(c.get("aspect", "")), "change": str(c.get("change", ""))}
            for c in changes
            if isinstance(c, dict)
        ]

        return {
            "success": True,
            "comparedWith": "",
            "hasChange": bool(data.get("hasChange", bool(changes))),
            "changes": changes,
            "summary": str(data.get("summary", "")),
        }

    except Exception as e:
        print(f"[AI 趋势对比] 对比失败，跳过: {e}")
        return fail
