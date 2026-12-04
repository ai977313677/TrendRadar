# coding=utf-8
"""
AI 客户端模块

基于 LiteLLM 的统一 AI 模型接口
支持 100+ AI 提供商（OpenAI、DeepSeek、Gemini、Claude、国内模型等）
"""

import os
from typing import Any, Dict, List

from litellm import completion


class AIClient:
    """统一的 AI 客户端（基于 LiteLLM）"""

    def __init__(self, config: Dict[str, Any]):
        """
        初始化 AI 客户端

        Args:
            config: AI 配置字典
                - MODEL: 模型标识（格式: provider/model_name）
                - API_KEY: API 密钥
                - API_BASE: API 基础 URL（可选）
                - TEMPERATURE: 采样温度
                - MAX_TOKENS: 最大生成 token 数
                - TIMEOUT: 请求超时时间（秒）
                - NUM_RETRIES: 重试次数（可选）
                - FALLBACK_MODELS: 备用模型列表（可选）
                - EXTRA_PARAMS: 透传给 LiteLLM 的额外参数（可选），如
                  extra_headers、top_p、presence_penalty、stop 等
        """
        self.model = config.get("MODEL", "deepseek/deepseek-chat")
        self.api_key = config.get("API_KEY") or os.environ.get("AI_API_KEY", "")
        self.api_base = config.get("API_BASE", "")
        self.temperature = config.get("TEMPERATURE", 1.0)
        self.max_tokens = config.get("MAX_TOKENS", 5000)
        self.timeout = config.get("TIMEOUT", 120)
        self.num_retries = config.get("NUM_RETRIES", 2)
        self.fallback_models = config.get("FALLBACK_MODELS", [])
        # config.yaml 中 ai.extra_params 的透传参数（如自定义请求头）
        self.extra_params = config.get("EXTRA_PARAMS") or {}
        if not isinstance(self.extra_params, dict):
            print(
                f"[AI] 配置错误: ai.extra_params 应为字典，"
                f"当前为 {type(self.extra_params).__name__}，已忽略"
            )
            self.extra_params = {}
        # 最近一次调用的结束原因，length 表示输出被 max_tokens 截断
        self.last_finish_reason = None

    def chat(
        self,
        messages: List[Dict[str, str]],
        **kwargs
    ) -> str:
        """
        调用 AI 模型进行对话

        Args:
            messages: 消息列表，格式: [{"role": "system/user/assistant", "content": "..."}]
            **kwargs: 额外参数，会覆盖默认配置

        Returns:
            str: AI 响应内容

        Raises:
            Exception: API 调用失败时抛出异常
        """
        # 构建请求参数
        # stage 仅用于用量日志归因，必须在合并 extra_params 前取出，避免透传给 LiteLLM
        stage = str(kwargs.pop("stage", "") or "-")
        params = {
            "model": self.model,
            "messages": messages,
            "temperature": kwargs.get("temperature", self.temperature),
            "timeout": kwargs.get("timeout", self.timeout),
            "num_retries": kwargs.get("num_retries", self.num_retries),
        }

        # 添加 API Key
        if self.api_key:
            params["api_key"] = self.api_key

        # 添加 API Base（如果配置了）
        if self.api_base:
            params["api_base"] = self.api_base

        # 添加 max_tokens（如果配置了且不为 0）
        max_tokens = kwargs.get("max_tokens", self.max_tokens)
        if max_tokens and max_tokens > 0:
            params["max_tokens"] = max_tokens

        # 添加 fallback 模型（如果配置了）
        if self.fallback_models:
            params["fallbacks"] = self.fallback_models

        # 合并配置文件中的 extra_params（如自定义请求头 extra_headers），
        # 再用调用方 kwargs 覆盖；两者均不覆盖上方已确定的核心参数，
        # 因此未配置 extra_params 时行为与原先完全一致
        for key, value in {**self.extra_params, **kwargs}.items():
            if key not in params:
                params[key] = value

        # 调用 LiteLLM
        response = completion(**params)

        # 记录 finish_reason：length 表示输出被 max_tokens 截断（JSON 会残缺）
        self.last_finish_reason = self._pick(response.choices[0], "finish_reason")

        # 记录本次调用的 token 用量（成本归因用）
        self._log_usage(response, messages, params, stage)

        # 提取响应内容
        # 某些模型/提供商返回 list（内容块）而非 str，统一转为 str
        content = response.choices[0].message.content
        if isinstance(content, list):
            content = "\n".join(
                item.get("text", str(item)) if isinstance(item, dict) else str(item)
                for item in content
            )
        return content or ""

    @staticmethod
    def _pick(obj: Any, key: str):
        """从 LiteLLM 的 usage（对象或 dict）中取值"""
        if obj is None:
            return None
        if isinstance(obj, dict):
            return obj.get(key)
        return getattr(obj, key, None)

    def _log_usage(
        self,
        response: Any,
        messages: List[Dict[str, str]],
        params: Dict[str, Any],
        stage: str = "-",
    ) -> None:
        """打印单次调用的 token 用量，便于成本归因（失败不影响主流程）"""
        try:
            usage = getattr(response, "usage", None)
            prompt_tokens = self._pick(usage, "prompt_tokens")
            completion_tokens = self._pick(usage, "completion_tokens")

            # 缓存命中 token：优先 prompt_tokens_details.cached_tokens，其次 DeepSeek 原生字段
            cached = None
            details = self._pick(usage, "prompt_tokens_details")
            if details is not None:
                cached = self._pick(details, "cached_tokens")
            if cached is None:
                cached = self._pick(usage, "prompt_cache_hit_tokens")

            prompt_chars = sum(
                len(m.get("content") or "") for m in messages if isinstance(m, dict)
            )

            # 实际计费的模型（LiteLLM fallback 命中时会与请求的 model 不同）
            actual_model = self._pick(response, "model") or "-"

            print(
                f"[AI用量] stage={stage} model={params.get('model')} actual={actual_model} "
                f"prompt={prompt_tokens if prompt_tokens is not None else '?'} "
                f"completion={completion_tokens if completion_tokens is not None else '?'} "
                f"cached={cached if cached is not None else '?'} "
                f"chars={prompt_chars} max_tokens={params.get('max_tokens', '-')} "
                f"finish={self.last_finish_reason or '-'}"
            )
        except Exception:
            # 用量统计属于可观测性，任何异常都不得影响正常调用
            pass

    def validate_config(self) -> tuple[bool, str]:
        """
        验证配置是否有效

        Returns:
            tuple: (是否有效, 错误信息)
        """
        if not self.model:
            return False, "未配置 AI 模型（model）"

        if not self.api_key:
            return False, "未配置 AI API Key，请在 config.yaml 或环境变量 AI_API_KEY 中设置"

        # 验证模型格式（应该包含 provider/model）
        if "/" not in self.model:
            return False, f"模型格式错误: {self.model}，应为 'provider/model' 格式（如 'deepseek/deepseek-chat'）"

        return True, ""
