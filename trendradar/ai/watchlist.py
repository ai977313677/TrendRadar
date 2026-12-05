# coding=utf-8
"""
长期观察清单模块（定制 G7，连续研判）

TrendRadar 新闻筛选之外的独立「长期观察」层：
- 新闻筛选回答“今天发生了什么”
- 长期观察回答“今天的新证据是否改变了我们对某个长期问题的判断”

架构（不引入数据库，仅用 JSON 文件）：
- config/watchlist.json                种子：人工维护的观察主题定义（判断以状态文件为准）
- ai_intelligence/watchlist.json       运行状态：判断状态数据库（AI 不可直接覆写）
- ai_intelligence/history/{date}.json  每日快照：回溯用，保留 history_days 天
- ai_intelligence/evidence.jsonl       证据流水：只追加，cap 淘汰的旧证据也在此保留

闭环：读取状态 → 注入提示词 → AI 输出增量 patch → Python 校验合并 → 保存。
AI 只产出更新建议（patch），合并由本模块完成——任何 AI 输出错误都不会破坏历史积累。

文档红线（实现均已落地）：
- 首跑只建基线，不填 null 猜测（提示词规则 7）
- 无证据保持静默，不为了更新而更新（提示词规则 2）
- 证据去重（url / event_id / 内容归一化）
- 单条新闻不得改变长期判断（提示词规则 3）
- 新主题建议只进 pending_suggestions，人工确认后才会加入种子（自动合并不采纳）
- 证据数组封顶：单主题每日 max_evidence_per_topic 条，每方向总数 evidence_cap 条
- 状态流转校验：仅允许 8 种状态，“已归档”为终态
"""

import hashlib
import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from trendradar.ai.client import AIClient
from trendradar.ai.prompt_loader import load_prompt_template

SEED_FILE = "watchlist.json"
PROMPT_FILE = "ai_watchlist_prompt.txt"

STATE_KEY = "ai_intelligence/watchlist.json"
HISTORY_KEY_PREFIX = "ai_intelligence/history/"
# 证据流水（只追加，不覆盖）：完整保留历史证据链，
# watchlist.json 里因 evidence_cap 被淘汰的旧证据在这里依然可查
EVIDENCE_LOG_KEY = "ai_intelligence/evidence.jsonl"

# 8 种状态（global_rules.status_options），"已归档" 为终态
STATUS_OPTIONS = [
    "待建立基线",
    "观察中",
    "得到支持",
    "出现反证",
    "判断调整",
    "判断失效",
    "暂时静默",
    "已归档",
]
TERMINAL_STATUS = "已归档"

# 4 种证据类型
EVIDENCE_TYPES = ["支持证据", "反向证据", "背景证据", "弱信号"]
# 反向证据归入 evidence_against，其余三种归入 evidence_for
EVIDENCE_TYPE_TO_FIELD = {
    "支持证据": "evidence_for",
    "背景证据": "evidence_for",
    "弱信号": "evidence_for",
    "反向证据": "evidence_against",
}
CONFIDENCE_LEVELS = ["低", "中", "高"]

# 状态迁移时提示词未提供 change_reason 的兜底文案
_DEFAULT_REASON = "AI 未提供变更原因"

_STATE_SCHEMA = "long-term-watchlist-v1"


class WatchlistManager:
    """长期观察清单管理器：读取状态 → 构建 prompt → AI patch → 校验合并 → 保存"""

    def __init__(
        self,
        ai_config: Dict[str, Any],
        watchlist_config: Dict[str, Any],
        storage_manager: Any,
        get_time_func,
        debug: bool = False,
    ):
        """
        Args:
            ai_config: AI 配置字典（_resolve_ai_config 的输出）
            watchlist_config: ai_analysis.watchlist 配置段（loader 的 WATCHLIST 字典）
            storage_manager: 存储后端（save_json_report / load_json_report）
            get_time_func: 返回 "YYYY-MM-DD HH:MM:SS" 的函数
            debug: 调试模式（打印完整提示词与响应）
        """
        self.client = AIClient(ai_config)
        self.config = watchlist_config or {}
        self.storage = storage_manager
        self.get_time_func = get_time_func
        self.debug = debug
        self.news_limit = _int_config(self.config, "NEWS_LIMIT", 150)
        self.max_evidence_per_topic = _int_config(self.config, "MAX_EVIDENCE_PER_TOPIC", 5)
        self.evidence_cap = _int_config(self.config, "EVIDENCE_CAP", 10)
        self.history_days = _int_config(self.config, "HISTORY_DAYS", 30)

        self.system_prompt, self.user_prompt_template = load_prompt_template(
            PROMPT_FILE, label="长期观察"
        )
        self.seed = self._load_seed()

    # ========================================
    # 种子与状态加载
    # ========================================

    def _load_seed(self) -> Optional[Dict[str, Any]]:
        """加载 config/watchlist.json 种子文件（主题定义的人工权威来源）"""
        path = _config_root() / SEED_FILE
        if not path.exists():
            print(f"[长期观察] 种子文件不存在，功能跳过: {path}")
            return None
        try:
            seed = json.loads(path.read_text(encoding="utf-8"))
        except Exception as e:
            print(f"[长期观察] 种子文件解析失败，功能跳过: {e}")
            return None

        observations = seed.get("observations")
        if not isinstance(observations, list) or not observations:
            print("[长期观察] 种子文件缺少 observations，功能跳过")
            return None

        ids = []
        for obs in observations:
            if isinstance(obs, dict) and obs.get("id"):
                ids.append(str(obs["id"]))
            else:
                print("[长期观察] 种子存在缺少 id 的主题，已忽略")
        if not ids:
            print("[长期观察] 种子无有效主题，功能跳过")
            return None

        # global_rules 以种子为准（供提示词与校验共享），缺省用内置兜底
        rules = seed.get("global_rules") or {}
        seed["_status_options"] = rules.get("status_options") or STATUS_OPTIONS
        seed["_evidence_types"] = rules.get("evidence_types") or EVIDENCE_TYPES
        seed["_confidence_levels"] = rules.get("confidence_levels") or CONFIDENCE_LEVELS
        return seed

    def load_state(self, date: str) -> Optional[Dict[str, Any]]:
        """
        加载运行状态（ai_intelligence/watchlist.json）。

        - 首次运行：从种子初始化（各主题采用 initial_state，不填 null 猜测）
        - 已有状态：以种子为主题集合的权威来源：
          · 种子新增的主题 → 自动初始化并加入状态
          · 状态中已不在种子的主题 → 丢弃（人工删除即生效）
          · 主题元数据（topic/layer/scope 等）以种子为准，判断与证据保留状态
        """
        if self.seed is None:
            return None

        seed_ids = {str(o["id"]): o for o in self.seed["observations"] if o.get("id")}

        state: Optional[Dict[str, Any]] = None
        raw = self.storage.load_json_report(STATE_KEY)
        if raw:
            try:
                state = json.loads(raw)
            except Exception as e:
                print(f"[长期观察] 状态文件损坏，将基于种子重建（历史判断丢失）: {e}")
                state = None

        if not isinstance(state, dict) or not isinstance(state.get("observations"), list):
            # 首跑：只建基线——原样采纳种子 initial_state，不做任何推断
            state = {
                "schema": _STATE_SCHEMA,
                "watchlist_name": self.seed.get("watchlist_name"),
                "created_at": self.seed.get("created_at") or date,
                "updated_at": date,
                "global_rules": {
                    key: self.seed.get(key)
                    for key in ("principles",) if self.seed.get("principles")
                },
                "status_options": self.seed["_status_options"],
                "evidence_types": self.seed["_evidence_types"],
                "confidence_levels": self.seed["_confidence_levels"],
                "observations": [],
                "pending_suggestions": [],
                "last_update": {"date": date, "global_summary": "初始化基线", "applied_topics": 0},
            }
            print(f"[长期观察] 初始化观察状态（{len(seed_ids)} 个主题，状态来自种子基线）")

        # 重建主题集合：种子为准，保留已积累的判断与证据
        existing = {
            str(o.get("id")): o for o in state["observations"] if isinstance(o, dict) and o.get("id")
        }
        merged: List[Dict[str, Any]] = []
        for obs_id, seed_obs in seed_ids.items():
            old = existing.get(obs_id)
            new_obs = _copy_seed_observation(seed_obs)
            if old:
                # 元数据用种子，判断/证据/动作沿用旧状态
                st = old.get("state") if isinstance(old.get("state"), dict) else {}
                new_obs["state"] = _normalize_state(st, date)
            merged.append(new_obs)

        dropped = set(existing) - set(seed_ids)
        if dropped:
            print(f"[长期观察] 以下主题已从种子移除，状态同步丢弃: {sorted(dropped)}")

        state["observations"] = merged
        state["status_options"] = self.seed["_status_options"]
        state["evidence_types"] = self.seed["_evidence_types"]
        state["confidence_levels"] = self.seed["_confidence_levels"]
        if not isinstance(state.get("pending_suggestions"), list):
            state["pending_suggestions"] = []
        if not isinstance(state.get("last_update"), dict):
            state["last_update"] = {"date": date, "global_summary": None, "applied_topics": 0}
        return state

    # ========================================
    # 提示词构建
    # ========================================

    def build_watch_state_text(self, state: Dict[str, Any]) -> str:
        """紧凑观察状态文本（不注入全量 watch_signals / verification_metrics，省 token）"""
        blocks: List[str] = []
        for obs in state["observations"]:
            st = obs.get("state") or {}
            if st.get("status") == TERMINAL_STATUS:
                continue  # 已归档主题不再注入

            ev_lines = []
            for field, tag in (("evidence_for", "支持"), ("evidence_against", "反向")):
                items = st.get(field) or []
                recent = sorted(items, key=lambda x: str(x.get("date") or ""), reverse=True)[:3]
                for ev in recent:
                    ev_lines.append(
                        f"  - [{tag}|{ev.get('date') or '?'}] {_clip(ev.get('content'), 80)}"
                        f"（{ev.get('source') or '未知来源'}）"
                    )
                if not items:
                    ev_lines.append(f"  - [{tag}] 暂无")

            blocks.append(
                f"### [{obs.get('id')}] {obs.get('topic')}（{obs.get('layer')}，优先级 {obs.get('priority')}）\n"
                f"状态: {st.get('status')} | 置信度: {st.get('confidence') or '未定'}"
                f" | 最近复盘: {st.get('last_reviewed') or '从未'}\n"
                f"核心问题: {obs.get('core_question')}\n"
                f"观察边界: {' / '.join(obs.get('scope') or [])}\n"
                f"观察目的: {obs.get('observation_purpose')}\n"
                f"当前判断: {st.get('current_judgment') or '「尚无判断（待建立基线）」'}\n"
                f"既有证据（支持 {len(st.get('evidence_for') or [])} 条 / 反向 {len(st.get('evidence_against') or [])} 条，仅列最近 3 条）:\n"
                + "\n".join(ev_lines)
                + f"\n下一步: {st.get('next_action') or '未设置'}"
            )
        return "\n\n".join(blocks)

    def build_news_digest(self, stats, rss_items, search_items) -> str:
        """当日新闻紧凑摘要（带编号与 url，供 AI 标注证据来源与 event_id）"""
        lines: List[str] = []
        seq = 0

        def _push_group(group_name: str, titles: Any) -> None:
            nonlocal seq
            if not isinstance(titles, list) or seq >= self.news_limit:
                return
            if group_name:
                lines.append(f"【{group_name}】")
            for t in titles:
                if seq >= self.news_limit:
                    lines.append(f"（新闻超过 {self.news_limit} 条，已截断）")
                    break
                if not isinstance(t, dict):
                    continue
                seq += 1
                source = t.get("source_name") or t.get("feed_name") or "未知"
                url = t.get("url") or ""
                rank = t.get("rank")
                rank_txt = f" #{rank}" if isinstance(rank, int) and rank else ""
                url_txt = f" | {url}" if url else ""
                lines.append(
                    f"- N{seq}[{source}]{rank_txt} {_clip(t.get('title'), 90)}{url_txt}"
                )

        for stat in stats or []:
            if isinstance(stat, dict):
                _push_group(str(stat.get("word") or ""), stat.get("titles"))
        if rss_items:
            lines.append("【RSS】")
            for stat in rss_items:
                if isinstance(stat, dict):
                    _push_group("", stat.get("titles"))
        if search_items:
            lines.append("【搜索】")
            for stat in search_items:
                if isinstance(stat, dict):
                    _push_group("", stat.get("titles"))

        if not lines:
            return "（今日无新闻）"
        return f"（共 {seq} 条，编号 N1..N{seq}）\n" + "\n".join(lines)

    def build_analysis_digest(self, ai_result: Any) -> str:
        """今日 AI 分析结论摘要（供观察更新参考，总量收敛）"""
        parts: List[str] = []
        blocks = getattr(ai_result, "aiBlocks", None)
        if isinstance(blocks, list):
            titles = {b.get("id"): b.get("title") for b in blocks if isinstance(b, dict)}
            for b in blocks:
                if not isinstance(b, dict):
                    continue
                title = b.get("title") or titles.get(b.get("id")) or ""
                for line in b.get("items") or []:
                    if isinstance(line, str) and line.strip():
                        parts.append(f"- {title}: {_clip(line, 120)}")
                        break  # 每个板块取第一条，控制篇幅
            if parts:
                return "\n".join(parts[:15])
        text = (getattr(ai_result, "response", None) or "").strip()
        return _clip(text, 2000) if text else "（本次分析无可用结论）"

    def build_messages(self, state: Dict[str, Any], news_text: str, analysis_text: str) -> List[Dict[str, str]]:
        """组装消息列表（占位符用 replace，避免与 JSON 示例中的花括号冲突）"""
        system = self.system_prompt.replace("{language}", "中文")
        user = self.user_prompt_template
        user = user.replace("{current_time}", str(self.get_time_func()))
        user = user.replace("{watchlist_state}", self.build_watch_state_text(state))
        user = user.replace("{news_digest}", news_text)
        user = user.replace("{analysis_digest}", analysis_text)
        return [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]

    # ========================================
    # 主流程
    # ========================================

    def run_update(self, ai_result: Any, stats, rss_items, search_items) -> Optional[Dict[str, Any]]:
        """
        执行一次长期观察更新。

        Returns:
            更新后的状态字典（已保存并生成当日快照）；
            AI 调用/解析失败或功能不可用时返回 None（当天可由后续分析窗口重试）。
        """
        if self.seed is None or not self.system_prompt:
            return None

        date = str(self.get_time_func()).split(" ")[0]
        state = self.load_state(date)
        if state is None:
            return None

        valid, err_msg = self.client.validate_config()
        if not valid:
            print(f"[长期观察] AI 配置无效: {err_msg}")
            return None

        news_text = self.build_news_digest(stats, rss_items, search_items)
        analysis_text = self.build_analysis_digest(ai_result)
        messages = self.build_messages(state, news_text, analysis_text)

        if self.debug:
            print("[长期观察][debug] ===== system =====\n" + messages[0]["content"])
            print("[长期观察][debug] ===== user =====\n" + messages[1]["content"])

        try:
            response = self.client.chat(messages, stage="watchlist")
        except Exception as e:
            print(f"[长期观察] AI 调用失败（当天可重试）: {e}")
            return None

        if self.debug:
            print("[长期观察][debug] ===== response =====\n" + str(response))
        if self.client.last_finish_reason == "length":
            print("[长期观察] 响应被 max_tokens 截断，patch 可能不完整")

        patch = _extract_json(response)
        if not isinstance(patch, dict):
            print("[长期观察] 响应无法解析为 JSON patch（当天可重试），响应前 200 字: "
                  + _clip(response, 200))
            return None

        evidence_log: List[Dict[str, Any]] = []
        new_state, applied, evidence_added, skipped = self.merge_patch(
            state, patch, date, log_sink=evidence_log
        )
        new_state["updated_at"] = date
        new_state["last_update"] = {
            "date": date,
            "global_summary": _clip(patch.get("global_summary"), 300),
            "applied_topics": applied,
            "evidence_added": evidence_added,
        }

        # 无任何更新也要落盘 + 快照：表示“今天已研判过”，避免当天重复消耗模型
        self.save_state(new_state, date)
        if evidence_log:
            self._append_evidence_log(evidence_log)
        print(
            f"[长期观察] 更新完成: 应用主题 {applied} 个 / 新增证据 {evidence_added} 条"
            f" / 跳过 {skipped} 条 / 建议 {len(new_state.get('pending_suggestions') or [])} 条待确认"
        )
        return new_state

    # ========================================
    # patch 校验与合并（AI 不可直接覆写状态）
    # ========================================

    def merge_patch(
        self,
        state: Dict[str, Any],
        patch: Dict[str, Any],
        date: str,
        log_sink: Optional[List[Dict[str, Any]]] = None,
    ) -> Tuple[Dict[str, Any], int, int, int]:
        """
        校验并合并 AI patch。返回 (新状态, 应用主题数, 新增证据数, 跳过条数)。

        log_sink：可选列表，本批被采纳的证据（含 topic_id/topic）会追加进去，
        供 run_update 写入 evidence.jsonl 只追加流水。

        校验规则：
        - 未知主题 id → 跳过
        - 已归档主题 → 跳过（终态）
        - 状态/证据类型/置信度不在合法集合 → 拒绝该字段或该条证据
        - 证据去重：url / event_id（非 N 编号）/ 归一化内容，任一命中即视为重复
        - 每主题每日新增证据 ≤ max_evidence_per_topic；每方向总量 ≤ evidence_cap
        - 无证据且无字段变更的主题 → 完全不触碰（静默）
        - 新主题建议 → pending_suggestions（人工确认，不自动加入）
        """
        new_state = json.loads(json.dumps(state, ensure_ascii=False))  # 深拷贝，失败不影响原状态
        by_id = {str(o.get("id")): o for o in new_state["observations"]}

        applied = 0
        evidence_added = 0
        skipped = 0

        updates = patch.get("updates")
        if not isinstance(updates, list):
            updates = []

        for upd in updates:
            if not isinstance(upd, dict):
                skipped += 1
                continue
            obs = by_id.get(str(upd.get("id")))
            if obs is None:
                print(f"[长期观察] 未知主题 id，已跳过: {upd.get('id')}")
                skipped += 1
                continue
            st = obs["state"]
            if st.get("status") == TERMINAL_STATUS:
                skipped += 1
                continue

            changed = False
            added_count = 0
            evidence = upd.get("new_evidence")
            evidence = evidence if isinstance(evidence, list) else []

            for ev in evidence[: self.max_evidence_per_topic]:
                normalized = _normalize_evidence(ev, date)
                if normalized is None:
                    skipped += 1
                    continue
                field = EVIDENCE_TYPE_TO_FIELD[normalized["type"]]
                bucket = st.get(field) or []
                if _evidence_key(normalized) in {_evidence_key(x) for x in bucket}:
                    skipped += 1  # 重复证据，静默丢弃
                    continue
                bucket.append(normalized)
                st[field] = self._cap_evidence(bucket)
                added_count += 1
                changed = True
                if log_sink is not None:
                    log_sink.append({
                        **normalized,
                        "topic_id": obs.get("id"),
                        "topic": obs.get("topic"),
                    })

            evidence_added += added_count

            # 状态流转校验：to 必须合法；“已归档”为终态（只进不出）
            status_change = upd.get("status_change")
            if isinstance(status_change, dict) and status_change.get("to"):
                new_status = str(status_change["to"]).strip()
                if new_status not in new_state["status_options"]:
                    print(f"[长期观察] 非法状态值 {new_status!r}，保持原状态（主题 {obs['id']}）")
                elif new_status != st.get("status"):
                    if st.get("status") == TERMINAL_STATUS:
                        print(f"[长期观察] 主题 {obs['id']} 已归档，拒绝状态迁移")
                    else:
                        st["status"] = new_status
                        changed = True

            judgment = upd.get("judgment_change")
            if isinstance(judgment, str) and judgment.strip():
                st["current_judgment"] = _clip(judgment.strip(), 300)
                changed = True

            confidence = upd.get("confidence_change")
            if isinstance(confidence, str) and confidence.strip() in new_state["confidence_levels"]:
                st["confidence"] = confidence.strip()
                changed = True

            next_action = upd.get("next_action_change")
            if isinstance(next_action, str) and next_action.strip():
                st["next_action"] = _clip(next_action.strip(), 120)
                changed = True

            if not changed:
                skipped += 1  # 无证据且无变更 → 静默，不触碰
                continue

            reason = upd.get("change_reason")
            st["last_change"] = {
                "date": date,
                "reason": _clip(reason, 200) if isinstance(reason, str) and reason.strip() else _DEFAULT_REASON,
                "evidence_added": added_count,
            }
            st["last_reviewed"] = date
            applied += 1

        # 新主题建议 → 待人工确认，绝不自动加入观察集合
        suggestions = patch.get("new_topic_suggestions")
        if isinstance(suggestions, list):
            pending = [
                s for s in new_state.get("pending_suggestions") or []
                if isinstance(s, dict)
            ]
            known_topics = {str(o.get("topic")) for o in new_state["observations"]}
            for s in suggestions[:5]:
                if not isinstance(s, dict):
                    continue
                topic = _clip(s.get("topic"), 60)
                if not topic or topic in known_topics:
                    continue
                pending.append({
                    "topic": topic,
                    "core_question": _clip(s.get("core_question"), 120),
                    "reason": _clip(s.get("reason"), 200),
                    "suggested_at": date,
                })
                known_topics.add(topic)
            new_state["pending_suggestions"] = pending[-10:]  # 上限 10 条
            if pending and pending != (state.get("pending_suggestions") or []):
                print(f"[长期观察] 新主题建议已加入待确认列表（共 {len(new_state['pending_suggestions'])} 条）")

        return new_state, applied, evidence_added, skipped

    def _cap_evidence(self, bucket: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """证据总量封顶：超出 evidence_cap 时，优先淘汰最旧的背景证据/弱信号，再淘汰最旧证据"""
        if len(bucket) <= self.evidence_cap:
            return bucket
        weak_first = sorted(
            bucket,
            key=lambda x: (
                0 if x.get("type") in ("背景证据", "弱信号") else 1,
                str(x.get("date") or ""),
            ),
        )
        keep_ids = {id(x) for x in weak_first[: self.evidence_cap]}
        return [x for x in bucket if id(x) in keep_ids]

    # ========================================
    # 保存与快照
    # ========================================

    def save_state(self, state: Dict[str, Any], date: str) -> None:
        """保存运行状态 + 当日快照（覆盖）+ 清理过期快照"""
        try:
            content = json.dumps(state, ensure_ascii=False, indent=2)
            self.storage.save_json_report(STATE_KEY, content)
            self.storage.save_json_report(f"{HISTORY_KEY_PREFIX}{date}.json", content)
            self._prune_history(date)
        except Exception as e:
            print(f"[长期观察] 状态保存失败: {e}")

    def _append_evidence_log(self, entries: List[Dict[str, Any]]) -> None:
        """追加证据流水到 ai_intelligence/evidence.jsonl（只追加，不覆盖）

        每行一条：{topic_id, topic, type, content, source, url, event_id, date, merged_at}。
        只记录 merge_patch 实际采纳的证据（重复/非法证据不进流水）。
        watchlist.json 里因 evidence_cap 被淘汰的旧证据在此完整保留，
        用于回溯“哪些证据促成了判断变化”。失败不影响主流程。
        """
        try:
            merged_at = str(self.get_time_func())
            lines = "".join(
                json.dumps({**e, "merged_at": merged_at}, ensure_ascii=False) + "\n"
                for e in entries
            )
            data_dir = getattr(self.storage, "data_dir", None)
            if data_dir:
                # 本地后端：文件追加，历史行不动
                path = Path(data_dir) / "json" / "ai_intelligence" / "evidence.jsonl"
                path.parent.mkdir(parents=True, exist_ok=True)
                with open(path, "a", encoding="utf-8") as f:
                    f.write(lines)
            else:
                # 其它后端无 append 语义：读旧内容拼接后覆盖（对调用方仍是只追加）
                old = self.storage.load_json_report(EVIDENCE_LOG_KEY) or ""
                self.storage.save_json_report(EVIDENCE_LOG_KEY, old + lines)
            print(f"[长期观察] 证据流水已追加 {len(entries)} 条 → {EVIDENCE_LOG_KEY}")
        except Exception as e:
            print(f"[长期观察] 证据流水追加失败（不影响主流程）: {e}")

    def _prune_history(self, today: str) -> None:
        """按天清理历史快照（仅本地后端支持；远端后端静默跳过）"""
        try:
            data_dir = getattr(self.storage, "data_dir", None)
            if not data_dir:
                return
            hist_dir = Path(data_dir) / "json" / "ai_intelligence" / "history"
            if not hist_dir.exists():
                return
            cutoff = (datetime.strptime(today, "%Y-%m-%d") - timedelta(days=self.history_days)).date().isoformat()
            removed = 0
            for path in hist_dir.glob("*.json"):
                stem = path.stem
                if re.fullmatch(r"\d{4}-\d{2}-\d{2}", stem) and stem < cutoff:
                    path.unlink()
                    removed += 1
            if removed:
                print(f"[长期观察] 已清理 {removed} 份过期快照（保留 {self.history_days} 天）")
        except Exception:
            pass  # 清理属于可观测性操作，失败不影响主流程


# ========================================
# 供调度器使用的模块级工具
# ========================================


def already_updated_today(storage_manager: Any, date: str) -> bool:
    """当天是否已经执行过观察更新（存在当日快照即视为已执行，保证每天最多一次）"""
    try:
        raw = storage_manager.load_json_report(f"{HISTORY_KEY_PREFIX}{date}.json")
        return bool(raw)
    except Exception:
        return False


def build_watchlist_overview(state: Any) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """
    运行状态 → APP 数据契约的 watchlistOverview（camelCase）。
    供 index.json 使用；state 无效时返回空列表。
    """
    if not isinstance(state, dict) or not isinstance(state.get("observations"), list):
        return [], None
    rows: List[Dict[str, Any]] = []
    for obs in state["observations"]:
        if not isinstance(obs, dict):
            continue
        st = obs.get("state") if isinstance(obs.get("state"), dict) else {}
        rows.append({
            "id": obs.get("id"),
            "topic": obs.get("topic"),
            "layer": obs.get("layer"),
            "priority": obs.get("priority"),
            "status": st.get("status"),
            "currentJudgment": st.get("current_judgment"),
            "confidence": st.get("confidence"),
            "evidenceFor": len(st.get("evidence_for") or []),
            "evidenceAgainst": len(st.get("evidence_against") or []),
            "lastReviewed": st.get("last_reviewed"),
            "nextAction": st.get("next_action"),
        })
    rows.sort(key=lambda r: (r.get("priority") is None, r.get("priority") or 0))
    updated = None
    last_update = state.get("last_update")
    if isinstance(last_update, dict):
        updated = last_update.get("date") or state.get("updated_at")
    return rows, updated or state.get("updated_at")


# ========================================
# 内部工具函数
# ========================================


def _config_root() -> Path:
    """config 目录（与 prompt_loader 同源）"""
    from trendradar.ai.prompt_loader import _CONFIG_ROOT

    return _CONFIG_ROOT


def _clip(value: Any, limit: int) -> str:
    """裁剪字符串到指定长度，非字符串转为空串"""
    if value is None:
        return ""
    text = str(value).strip().replace("\n", " ")
    return text[:limit]


def _int_config(config: Dict[str, Any], key: str, default: int) -> int:
    """读取整型配置，非法值回退默认"""
    try:
        value = int(config.get(key, default))
        return value if value > 0 else default
    except (TypeError, ValueError):
        return default


def _normalize_state(st: Dict[str, Any], date: str) -> Dict[str, Any]:
    """规范化单个主题的运行状态（补齐缺失字段，证据结构统一）"""
    return {
        "status": st.get("status") or "待建立基线",
        "current_judgment": st.get("current_judgment"),
        "confidence": st.get("confidence"),
        "evidence_for": [_e for _e in (st.get("evidence_for") or []) if isinstance(_e, dict)],
        "evidence_against": [_e for _e in (st.get("evidence_against") or []) if isinstance(_e, dict)],
        "baseline": st.get("baseline"),
        "last_reviewed": st.get("last_reviewed"),
        "last_change": st.get("last_change") if isinstance(st.get("last_change"), dict) else None,
        "next_action": st.get("next_action"),
    }


def _copy_seed_observation(seed_obs: Dict[str, Any]) -> Dict[str, Any]:
    """种子主题 → 运行状态主题（state 来自 initial_state，其余元数据原样保留）"""
    obs = dict(seed_obs)
    initial = obs.pop("initial_state", None)
    obs["state"] = _normalize_state(initial if isinstance(initial, dict) else {}, "")
    return obs


def _normalize_evidence(ev: Any, default_date: str) -> Optional[Dict[str, Any]]:
    """校验并规范化单条证据；非法证据返回 None"""
    if not isinstance(ev, dict):
        return None
    ev_type = str(ev.get("type") or "").strip()
    if ev_type not in EVIDENCE_TYPES:
        return None
    content = _clip(ev.get("content"), 200)
    if not content:
        return None
    ev_date = str(ev.get("date") or "").strip() or default_date
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", ev_date):
        ev_date = default_date
    url = _clip(ev.get("url"), 500)
    event_id = _clip(ev.get("event_id"), 500)
    return {
        "type": ev_type,
        "content": content,
        "source": _clip(ev.get("source"), 60) or "未知来源",
        "url": url,
        "event_id": event_id or url or _content_fingerprint(content),
        "date": ev_date,
    }


def _evidence_key(ev: Dict[str, Any]) -> Tuple[str, str]:
    """
    证据去重键（url 优先，其次 event_id，最后内容指纹）。
    N 编号（如 N12）为当日新闻序号，跨天无意义，加日期作用域避免误判重复。
    """
    url = ev.get("url") or ""
    event_id = ev.get("event_id") or ""
    if url:
        return ("url", url.strip().lower())
    if event_id and not re.fullmatch(r"N\d+", str(event_id).strip(), re.IGNORECASE):
        return ("event", str(event_id).strip().lower())
    if event_id:
        return ("daily", f"{ev.get('date')}:{str(event_id).strip().lower()}")
    return ("content", _content_fingerprint(ev.get("content")))


def _content_fingerprint(content: Any) -> str:
    """内容归一化指纹（空白归零后取 md5 前 16 位）"""
    text = re.sub(r"\s+", "", str(content or ""))
    return hashlib.md5(text.encode("utf-8")).hexdigest()[:16]


def _extract_json(text: Any) -> Optional[Dict[str, Any]]:
    """
    从模型响应中提取 JSON 对象（多级兜底）：
    1. 直接解析
    2. 剥离 markdown 围栏
    3. 截取首个 { 到最后一个 } 的片段
    """
    if not text:
        return None
    raw = str(text).strip()

    for candidate in (
        raw,
        re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.MULTILINE).strip(),
    ):
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            continue

    start, end = raw.find("{"), raw.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(raw[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
    return None
