# coding=utf-8
"""
双层摘要（定制 G5，§8.5-8.8）

抓取链路：RSS 自带描述（≥ min_chars 时直接用）→ 内置 trafilatura 抓取器
→ 质量闸门（正文过短 / 与标题不匹配则放弃）→ 全文截断（max_chars）
→ enrich 角色模型生成短摘要（summary_max_chars 截断）→ 写入 article_contents 缓存。

规则：
- 池选取：筛选后条目（带 url）按 count 降序、rank 升序取 Top-K，URL 去重；
- 缓存命中（同 URL 永不重抓）直接复用 summary/fulltext；
- 抓取失败条目跳过（不进 summaries/fulltexts，分析器回退标题行）；
- 整体失败安全：任何异常返回空结果，不阻断主流程。
"""

from typing import Any, Callable, Dict, List, Optional, Tuple

from trendradar.ai.article_reader import BuiltinArticleReader
from trendradar.ai.client import AIClient
from trendradar.core.loader import AI_ROLE_ENRICH, _resolve_ai_config


def _rank_of(t: Dict[str, Any]) -> int:
    """条目排名（用于池内次级排序，无排名排最后）"""
    ranks = t.get("ranks") or []
    if ranks:
        try:
            return min(int(r) for r in ranks)
        except (TypeError, ValueError):
            return 9999
    rank = t.get("rank")
    try:
        return int(rank) if rank is not None else 9999
    except (TypeError, ValueError):
        return 9999


def select_pool(group_lists: List[Optional[List[Dict]]], top_k: int) -> List[Dict[str, Any]]:
    """从多个统计分组列表中选取 Top-K 带链接条目（URL 去重，count 降序、rank 升序、稳定排序）"""
    pool: List[Dict[str, Any]] = []
    for groups in group_lists or []:
        for group in groups or []:
            for t in group.get("titles") or []:
                if not isinstance(t, dict):
                    continue
                url = (t.get("url") or "").strip()
                if not url:
                    continue
                pool.append(t)
    pool.sort(key=lambda t: (-(t.get("count") or 0), _rank_of(t)))
    selected: List[Dict[str, Any]] = []
    seen = set()
    limit = max(0, top_k)
    for t in pool:
        if len(selected) >= limit:
            break
        url = (t.get("url") or "").strip()
        if url in seen:
            continue
        seen.add(url)
        selected.append(t)
    return selected


class ContentEnricher:
    """文章抓取 + cheap 摘要生成器（复用 AIClient，零改动）"""

    def __init__(
        self,
        ai_config: Dict[str, Any],
        enrich_config: Dict[str, Any],
        storage_manager,
        get_time_func: Optional[Callable] = None,
        debug: bool = False,
        reader=None,
    ):
        """
        Args:
            ai_config: config["AI"]（含 _PROFILES/_ROLES，按 enrich 角色解析）
            enrich_config: config["AI_ENRICH"]
            storage_manager: 存储管理器（文章缓存落库）
            get_time_func: 获取当前时间的函数
            debug: 调试模式
            reader: 文章抓取器（测试注入；None 时惰性构建 ArticleReader）
        """
        self.enrich_config = enrich_config or {}
        self.max_chars = int(self.enrich_config.get("MAX_CHARS", 1500) or 1500)
        self.summary_max_chars = int(self.enrich_config.get("SUMMARY_MAX_CHARS", 120) or 120)
        # 质量闸门：正文过短或与标题不匹配时放弃，避免用垃圾正文生成错摘要
        self.min_chars = int(self.enrich_config.get("MIN_CHARS", 300) or 300)
        self.min_overlap = float(self.enrich_config.get("MIN_TITLE_OVERLAP", 0.3) or 0.3)
        self.storage = storage_manager
        self.get_time_func = get_time_func
        self.debug = debug
        self._reader = reader
        self.client = AIClient(_resolve_ai_config(ai_config or {}, AI_ROLE_ENRICH))

    def _build_reader(self):
        """惰性构建文章抓取器：优先 mcp_server，缺失时回退内置 trafilatura 抓取器"""
        try:
            from mcp_server.tools.article_reader import ArticleReader
            return ArticleReader()
        except Exception:
            # 镜像里没有 mcp_server 属正常情况，内置抓取器才是生产路径
            return BuiltinArticleReader()

    @staticmethod
    def _title_overlap(title: str, content: str) -> float:
        """标题字符在正文中的覆盖率，用于识别抓错页面（导航/登录页等）"""
        noise = set("，。、！？：；\"'（）()《》【】[]-—|·…")
        chars = {c for c in (title or "") if c.strip() and c not in noise}
        if not chars:
            return 1.0
        hit = sum(1 for c in chars if c in content)
        return hit / len(chars)

    def build_summary_prompt(self, title: str, content: str) -> str:
        """构建摘要提示词（只允许复述文中事实，避免模型补充背景导致误判）"""
        return (
            "请为下面这篇文章写一条不超过"
            f"{self.summary_max_chars}字的中文摘要，只输出摘要本身，不要任何前缀或解释。\n"
            "要求：只复述正文中出现的事实，不要补充背景知识，不要评价或推测。\n\n"
            f"标题：{title}\n\n正文：\n{content}"
        )

    def _clip(self, text: str, limit: int) -> str:
        text = (text or "").strip()
        if limit > 0 and len(text) > limit:
            text = text[:limit].rstrip() + "..."
        return text

    def enrich_pool(
        self, group_lists: List[Optional[List[Dict]]]
    ) -> Tuple[Dict[str, str], Dict[str, str]]:
        """
        对池内条目执行 缓存查询→抓取→AI 摘要→落缓存。

        Returns:
            (summaries{url:摘要}, fulltexts{url:全文截断})；整体异常时返回 ({}, {})
        """
        summaries: Dict[str, str] = {}
        fulltexts: Dict[str, str] = {}
        try:
            top_k = int(self.enrich_config.get("TOP_K", 12) or 12)
            # 池放大到 top_k 的数倍：Top 条目大多已缓存，需向后找未缓存的"新条目"
            pool = select_pool(group_lists, max(top_k * 4, top_k))
            if not pool:
                return summaries, fulltexts

            reader = self._reader or self._build_reader()
            model = self.client.model
            fetched = 0

            for t in pool:
                if fetched >= top_k:
                    break

                url = (t.get("url") or "").strip()
                title = t.get("title") or ""

                # 缓存命中：同 URL 永不重抓
                cached = None
                try:
                    cached = self.storage.get_article_content(url)
                except Exception as e:
                    print(f"[AI摘要] 缓存读取失败 {url}: {e}")
                if cached:
                    summaries[url] = cached.get("summary") or ""
                    fulltexts[url] = cached.get("fulltext") or ""
                    continue

                if reader is None:
                    # 抓取器不可用：该条降级（摘要留空，分析器回退标题行）
                    continue

                # 只统计"实际尝试新抓取"的条数，缓存命中不占本轮预算
                fetched += 1

                # 正文来源：优先 RSS 自带描述（feed 自身提供，零抓取、可信度高）
                rss_desc = " ".join(str(t.get("summary") or "").split())
                source_title = title
                if len(rss_desc) >= self.min_chars:
                    fulltext = self._clip(rss_desc, self.max_chars)
                else:
                    result = reader.read_article(url, timeout=30, provider="auto")
                    data = result.get("data") or {} if result.get("success") else None
                    if not data:
                        error = (result.get("error") or {}).get("message", "未知错误")
                        print(f"[AI摘要] 抓取失败，跳过: {title[:40]} — {error}")
                        continue

                    source_title = str(data.get("title") or title)
                    raw = str(data.get("content") or "")

                    # 质量闸门：正文过短或与标题几乎无关，判定抓错页面，直接放弃
                    if len(raw) < self.min_chars:
                        print(f"[AI摘要] 正文过短({len(raw)}字)，跳过: {title[:40]}")
                        continue
                    if self._title_overlap(title, raw) < self.min_overlap:
                        print(f"[AI摘要] 正文与标题不匹配，跳过: {title[:40]}")
                        continue
                    fulltext = self._clip(raw, self.max_chars)

                summary = ""
                try:
                    summary = self.client.chat(
                        [{"role": "user", "content": self.build_summary_prompt(source_title, fulltext)}],
                        max_tokens=256,
                        stage="enrich",
                    )
                    summary = self._clip(summary, self.summary_max_chars)
                except Exception as e:
                    print(f"[AI摘要] 摘要生成失败，跳过: {title[:40]} — {e}")
                    continue

                summaries[url] = summary
                fulltexts[url] = fulltext

                try:
                    self.storage.save_article_content(url, source_title, summary, fulltext, model)
                except Exception as e:
                    print(f"[AI摘要] 缓存写入失败 {url}: {e}")

            if summaries:
                print(
                    f"[AI摘要] 完成: {len(summaries)} 条摘要"
                    f"（本轮新抓取 {fetched} 条，池大小 {len(pool)}）"
                )
            return summaries, fulltexts
        except Exception as e:
            print(f"[AI摘要] 执行失败（已降级跳过）: {e}")
            return {}, {}
