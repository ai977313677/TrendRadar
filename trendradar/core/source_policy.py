# coding=utf-8
"""
逐源参与策略（定制 G2）

每个信息源可独立配置三项参与控制：
- display: 展示区位置（main 主区 / pinned 置顶区 / both / hidden 隐藏）
- filter:  是否参与筛选（AI 筛选候选与关键词筛选）
- analysis: 是否参与 AI 分析

未配置的源默认 display=main、filter=true、analysis=true，与上游行为一致。
"""

from typing import Dict, List, Optional


class SourcePolicy:
    """逐源参与策略查询。策略缺失或源未配置时全部放行（上游行为不变）。"""

    DISPLAY_MAIN = "main"
    DISPLAY_PINNED = "pinned"
    DISPLAY_BOTH = "both"
    DISPLAY_HIDDEN = "hidden"
    _VALID_DISPLAY = {DISPLAY_MAIN, DISPLAY_PINNED, DISPLAY_BOTH, DISPLAY_HIDDEN}

    def __init__(self, policies: Optional[Dict[str, Dict[str, Dict]]] = None):
        # {"platform": {source_id: policy_dict}, "rss": {...}}
        self._policies = policies or {}

    @classmethod
    def from_config(cls, config: Optional[Dict]) -> "SourcePolicy":
        """从 loader 归一化后的 SOURCE_POLICY 配置构造。

        形状：{"platforms": [{id, name, display, filter, analysis}],
               "rss": [{id, name, display, filter, analysis}]}
        """
        policies: Dict[str, Dict[str, Dict]] = {}
        for kind, key in (("platform", "platforms"), ("rss", "rss")):
            entries = (config or {}).get(key) or []
            indexed: Dict[str, Dict] = {}
            for entry in entries:
                if not isinstance(entry, dict) or not entry.get("id"):
                    continue
                display = str(entry.get("display", cls.DISPLAY_MAIN)).strip()
                if display not in cls._VALID_DISPLAY:
                    display = cls.DISPLAY_MAIN
                indexed[str(entry["id"])] = {
                    "id": str(entry["id"]),
                    "name": str(entry.get("name", "")),
                    "display": display,
                    "filter": entry.get("filter", True),
                    "analysis": entry.get("analysis", True),
                }
            if indexed:
                policies[kind] = indexed
        return cls(policies)

    def is_configured(self) -> bool:
        return bool(self._policies)

    def get_policy(self, kind: str, source_id: str) -> Optional[Dict]:
        return self._policies.get(kind, {}).get(source_id)

    def in_filter(self, kind: str, source_id: str) -> bool:
        """是否参与筛选（AI 筛选候选 / 关键词筛选）"""
        policy = self.get_policy(kind, source_id)
        return True if policy is None else bool(policy.get("filter", True))

    def in_analysis(self, kind: str, source_id: str) -> bool:
        """是否参与 AI 分析"""
        policy = self.get_policy(kind, source_id)
        return True if policy is None else bool(policy.get("analysis", True))

    def in_main(self, kind: str, source_id: str) -> bool:
        """是否进入主展示区（HTML/推送/JSON 主数据）"""
        policy = self.get_policy(kind, source_id)
        if policy is None:
            return True
        return policy.get("display", self.DISPLAY_MAIN) in (
            self.DISPLAY_MAIN,
            self.DISPLAY_BOTH,
        )

    def is_pinned(self, kind: str, source_id: str) -> bool:
        """是否进入置顶展示区"""
        policy = self.get_policy(kind, source_id)
        if policy is None:
            return False
        return policy.get("display", self.DISPLAY_MAIN) in (
            self.DISPLAY_PINNED,
            self.DISPLAY_BOTH,
        )

    def filter_ids(self, kind: str, source_ids: List[str]) -> List[str]:
        """按筛选参与过滤 source_id 列表"""
        return [sid for sid in source_ids if self.in_filter(kind, sid)]

    def pinned_ids(self, kind: str, source_ids: List[str]) -> List[str]:
        """取列表中进入置顶区的 source_id 子集"""
        return [sid for sid in source_ids if self.is_pinned(kind, sid)]
