"""Pydantic config validation tests."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from tradingagents_cli.llm.config import AppConfig

FULL_MAPPING = {
    "fundamentals_analyst": "claude",
    "market_analyst": "codex",
    "news_analyst": "gemini",
    "social_media_analyst": "gemini",
    "bull_researcher": "claude",
    "bear_researcher": "gemini",
    "research_manager": "claude",
    "trader": "claude",
    "aggressive_debator": "gemini",
    "conservative_debator": "claude",
    "neutral_debator": "codex",
    "portfolio_manager": "claude",
}


class TestAppConfig:
    def test_full_mapping_loads(self) -> None:
        cfg = AppConfig(agent_cli_mapping=FULL_MAPPING)
        assert cfg.llm_provider == "cli"
        assert cfg.deep_think_cli == "claude"
        assert cfg.quick_think_cli == "gemini"

    def test_typo_in_agent_name_raises(self) -> None:
        bad = dict(FULL_MAPPING)
        del bad["fundamentals_analyst"]
        bad["fundamentals_anlyst"] = "claude"  # typo
        with pytest.raises(ValidationError):
            AppConfig(agent_cli_mapping=bad)

    def test_typo_in_cli_name_raises(self) -> None:
        bad = dict(FULL_MAPPING)
        bad["trader"] = "cluade"  # typo
        with pytest.raises(ValidationError):
            AppConfig(agent_cli_mapping=bad)

    def test_missing_agent_strict_raises(self) -> None:
        partial = dict(FULL_MAPPING)
        del partial["portfolio_manager"]
        with pytest.raises(ValueError, match="missing required entries"):
            AppConfig(agent_cli_mapping=partial)

    def test_missing_agent_non_strict_ok(self) -> None:
        partial = dict(FULL_MAPPING)
        del partial["news_analyst"]
        cfg = AppConfig(agent_cli_mapping=partial, agent_cli_mapping_strict=False)
        assert "news_analyst" not in cfg.agent_cli_mapping

    def test_timeout_bounds(self) -> None:
        with pytest.raises(ValidationError):
            AppConfig(agent_cli_mapping=FULL_MAPPING, deep_timeout=0)
        with pytest.raises(ValidationError):
            AppConfig(agent_cli_mapping=FULL_MAPPING, deep_timeout=10000)
        cfg = AppConfig(agent_cli_mapping=FULL_MAPPING, deep_timeout=300)
        assert cfg.deep_timeout == 300
