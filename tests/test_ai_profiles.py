"""定制 G1：角色化模型档案（profiles + roles）单测。

覆盖 _resolve_ai_config 解析规则与三处构造点接线，不发任何 API 请求。
"""

import os
import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch

with patch.dict(os.environ, {"LITELLM_LOCAL_MODEL_COST_MAP": "True"}):
    from trendradar.ai.translator import AITranslator
    from trendradar.core.loader import (
        AI_ROLE_ANALYSIS,
        AI_ROLE_FILTER,
        AI_ROLE_TRANSLATION,
        _load_ai_config,
        _resolve_ai_config,
    )


def make_ai_config(**overrides):
    config = {
        "MODEL": "global/model",
        "API_KEY": "global-key",
        "API_BASE": "https://global.example.invalid/v1",
        "TIMEOUT": 120,
        "TEMPERATURE": 1.0,
        "MAX_TOKENS": 5000,
        "NUM_RETRIES": 2,
        "FALLBACK_MODELS": [],
        "EXTRA_PARAMS": {},
        "_PROFILES": {},
        "_ROLES": {},
    }
    config.update(overrides)
    return config


PROFILES = {
    "cheap": {
        "model": "deepseek/deepseek-flash",
        "api_key_env": "DEEPSEEK_API_KEY",
        "temperature": 0.7,
        "max_tokens": 2000,
    },
    "strong": {
        "model": "deepseek/deepseek-v4-pro",
        "api_key": "profile-literal-key",
        "max_tokens": 8000,
    },
}


class ResolveAIConfigTests(unittest.TestCase):
    def test_load_ai_config_carries_profiles_and_roles(self):
        config_data = {
            "ai": {
                "model": "global/model",
                "profiles": PROFILES,
                "roles": {"filter": "cheap", "analysis": "strong"},
            }
        }
        ai_config = _load_ai_config(config_data)
        self.assertEqual(ai_config["_PROFILES"], PROFILES)
        # 定制 G4：profiles 非空时 diff 角色默认绑 strong
        self.assertEqual(
            ai_config["_ROLES"],
            {"filter": "cheap", "analysis": "strong", "diff": "strong"},
        )
        self.assertEqual(ai_config["MODEL"], "global/model")

    def test_load_ai_config_diff_role_default(self):
        """定制 G4：diff 角色默认绑 strong；无 profiles 时不注入"""
        # profiles 非空 + 用户显式配置 diff → 尊重用户配置
        ai_config = _load_ai_config({
            "ai": {"profiles": PROFILES, "roles": {"diff": "cheap"}}
        })
        self.assertEqual(ai_config["_ROLES"], {"diff": "cheap"})

        # profiles 非空 + 未配置 diff → 默认 strong
        ai_config = _load_ai_config({"ai": {"profiles": PROFILES}})
        self.assertEqual(ai_config["_ROLES"], {"diff": "strong"})

        # 无 profiles → 不注入默认绑定（diff 走全局兜底）
        ai_config = _load_ai_config({"ai": {}})
        self.assertEqual(ai_config["_ROLES"], {})

    def test_load_ai_config_diff_enabled_flag(self):
        """定制 G4：ai.ai_diff.enabled 默认 True，可被配置与环境变量覆盖"""
        ai_config = _load_ai_config({"ai": {}})
        self.assertTrue(ai_config["AI_DIFF_ENABLED"])

        ai_config = _load_ai_config({"ai": {"ai_diff": {"enabled": False}}})
        self.assertFalse(ai_config["AI_DIFF_ENABLED"])

        ai_config = _load_ai_config({"ai": {"ai_diff": {"enabled": True}}})
        self.assertTrue(ai_config["AI_DIFF_ENABLED"])

    def test_no_role_returns_global_fallback(self):
        ai_config = make_ai_config(_PROFILES=PROFILES)
        for role in (None, "", AI_ROLE_FILTER):
            with self.subTest(role=role):
                resolved = _resolve_ai_config(ai_config, role)
                self.assertEqual(resolved["MODEL"], "global/model")
                self.assertEqual(resolved["API_KEY"], "global-key")
                self.assertNotIn("_PROFILES", resolved)
                self.assertNotIn("_ROLES", resolved)

    def test_unbound_role_or_missing_profile_falls_back(self):
        ai_config = make_ai_config(
            _PROFILES=PROFILES,
            _ROLES={AI_ROLE_FILTER: "cheap", AI_ROLE_ANALYSIS: "ghost"},
        )
        # 档案缺失 → 回退全局 + 警告一次
        with redirect_stdout(StringIO()) as output:
            resolved = _resolve_ai_config(ai_config, AI_ROLE_ANALYSIS)
        self.assertEqual(resolved["MODEL"], "global/model")
        self.assertIn("ghost", output.getvalue())

    def test_profile_overrides_global_keys(self):
        ai_config = make_ai_config(_PROFILES=PROFILES, _ROLES={AI_ROLE_FILTER: "cheap"})
        resolved = _resolve_ai_config(ai_config, AI_ROLE_FILTER)
        self.assertEqual(resolved["MODEL"], "deepseek/deepseek-flash")
        self.assertEqual(resolved["TEMPERATURE"], 0.7)
        self.assertEqual(resolved["MAX_TOKENS"], 2000)
        # 未覆盖键沿用全局
        self.assertEqual(resolved["API_BASE"], "https://global.example.invalid/v1")
        self.assertEqual(resolved["TIMEOUT"], 120)
        self.assertEqual(resolved["NUM_RETRIES"], 2)

    def test_profile_literal_api_key_beats_global(self):
        ai_config = make_ai_config(_PROFILES=PROFILES, _ROLES={AI_ROLE_ANALYSIS: "strong"})
        resolved = _resolve_ai_config(ai_config, AI_ROLE_ANALYSIS)
        self.assertEqual(resolved["API_KEY"], "profile-literal-key")

    def test_profile_api_key_env_used_when_no_literal(self):
        ai_config = make_ai_config(_PROFILES=PROFILES, _ROLES={AI_ROLE_FILTER: "cheap"})
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "env-key"}):
            resolved = _resolve_ai_config(ai_config, AI_ROLE_FILTER)
        self.assertEqual(resolved["API_KEY"], "env-key")

    def test_profile_api_key_env_missing_falls_back_to_global(self):
        ai_config = make_ai_config(_PROFILES=PROFILES, _ROLES={AI_ROLE_FILTER: "cheap"})
        env_patch = patch.dict(os.environ, {"DEEPSEEK_API_KEY": ""})
        env_patch.start()
        self.addCleanup(env_patch.stop)
        resolved = _resolve_ai_config(ai_config, AI_ROLE_FILTER)
        self.assertEqual(resolved["API_KEY"], "global-key")

    def test_resolution_does_not_mutate_source(self):
        ai_config = make_ai_config(_PROFILES=PROFILES, _ROLES={AI_ROLE_FILTER: "cheap"})
        snapshot = {
            k: (dict(v) if isinstance(v, dict) else list(v) if isinstance(v, list) else v)
            for k, v in ai_config.items()
        }
        _resolve_ai_config(ai_config, AI_ROLE_FILTER)
        self.assertEqual(ai_config, snapshot)


class WiringSmokeTests(unittest.TestCase):
    """构造点接线冒烟：角色档案在 AIClient 构造前生效。"""

    def test_translator_uses_translation_role_profile(self):
        ai_config = make_ai_config(_PROFILES=PROFILES, _ROLES={AI_ROLE_TRANSLATION: "cheap"})
        translator = AITranslator({"ENABLED": False}, ai_config)
        self.assertEqual(translator.client.model, "deepseek/deepseek-flash")
        self.assertEqual(translator.client.max_tokens, 2000)


if __name__ == "__main__":
    unittest.main()
