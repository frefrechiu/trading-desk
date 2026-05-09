"""Tests for the patched GraphSetup._llm_for dispatch helper.

These are unit-only — they do NOT exercise the LangGraph build, just the
per-agent LLM selection logic.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

# GraphSetup imports langgraph at module load; skip cleanly if absent.
pytest.importorskip("langgraph")

from tradingagents_cli.graph.setup import GraphSetup  # noqa: E402
from tradingagents_cli.llm.cli_llm import (  # noqa: E402
    ClaudeCLILLM,
    CodexCLILLM,
    GeminiCLILLM,
)


def _make_setup(registry: dict | None, mapping: dict | None) -> GraphSetup:
    quick = MagicMock(name="quick_default")
    deep = MagicMock(name="deep_default")
    return GraphSetup(
        quick_thinking_llm=quick,
        deep_thinking_llm=deep,
        tool_nodes={},
        conditional_logic=MagicMock(),
        llm_registry=registry,
        agent_cli_mapping=mapping,
    )


class TestLlmFor:
    def test_no_registry_returns_default(self) -> None:
        setup = _make_setup(None, None)
        default = MagicMock()
        assert setup._llm_for("portfolio_manager", default) is default

    def test_no_mapping_returns_default(self) -> None:
        setup = _make_setup({"claude": ClaudeCLILLM()}, {})
        default = MagicMock()
        assert setup._llm_for("portfolio_manager", default) is default

    def test_unmapped_agent_returns_default(self) -> None:
        setup = _make_setup(
            {"claude": ClaudeCLILLM()},
            {"trader": "claude"},  # only trader is mapped
        )
        default = MagicMock()
        assert setup._llm_for("portfolio_manager", default) is default

    def test_mapped_agent_returns_registry_clone_with_label(self) -> None:
        setup = _make_setup(
            {"claude": ClaudeCLILLM(timeout=600), "gemini": GeminiCLILLM()},
            {"portfolio_manager": "claude"},
        )
        default = MagicMock()
        result = setup._llm_for("portfolio_manager", default)
        # Must be a NEW ClaudeCLILLM instance with agent_label set
        assert isinstance(result, ClaudeCLILLM)
        assert result is not setup.llm_registry["claude"]
        assert result.agent_label == "portfolio_manager"

    def test_mapped_agent_uses_correct_cli(self) -> None:
        setup = _make_setup(
            {
                "claude": ClaudeCLILLM(),
                "codex": CodexCLILLM(),
                "gemini": GeminiCLILLM(),
            },
            {
                "market_analyst": "codex",
                "news_analyst": "gemini",
                "portfolio_manager": "claude",
            },
        )
        default = MagicMock()
        assert isinstance(setup._llm_for("market_analyst", default), CodexCLILLM)
        assert isinstance(setup._llm_for("news_analyst", default), GeminiCLILLM)
        assert isinstance(setup._llm_for("portfolio_manager", default), ClaudeCLILLM)

    def test_missing_registry_entry_raises_per_spec(self) -> None:
        # Per spec §4.3 ("Never silently switch CLIs"), a mapping pointing to
        # a missing registry entry must raise loudly, not silently fall back.
        setup = _make_setup(
            {"claude": ClaudeCLILLM()},
            {"portfolio_manager": "ollama"},  # cli not in registry
        )
        default = MagicMock()
        with pytest.raises(RuntimeError, match="not in the LLM registry"):
            setup._llm_for("portfolio_manager", default)
