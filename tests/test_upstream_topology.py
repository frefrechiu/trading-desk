"""Pin the upstream agent factory set.

If TradingAgents adds, removes, or renames an agent factory upstream,
this test fails loudly so we catch the drift before users do (per
debate-gate §R1: upstream contract drift).
"""

from __future__ import annotations

from typing import get_args

import pytest

from tradingagents_cli.llm.config import AgentName

# These are the upstream factory function names exposed via `tradingagents_cli.agents.*`.
EXPECTED_FACTORIES = {
    "create_fundamentals_analyst",
    "create_market_analyst",
    "create_news_analyst",
    "create_social_media_analyst",
    "create_bull_researcher",
    "create_bear_researcher",
    "create_research_manager",
    "create_trader",
    "create_aggressive_debator",
    "create_conservative_debator",
    "create_neutral_debator",
    "create_portfolio_manager",
}

# The Literal[AgentName] set — must equal {factory_name.removeprefix('create_')}.
EXPECTED_AGENT_NAMES = {f.removeprefix("create_") for f in EXPECTED_FACTORIES}


def test_agent_name_literal_matches_upstream_factories() -> None:
    """Catch upstream additions / removals."""
    declared = set(get_args(AgentName))
    assert declared == EXPECTED_AGENT_NAMES, (
        f"AgentName Literal drifted from upstream factory set.\n"
        f"  Only in AgentName: {declared - EXPECTED_AGENT_NAMES}\n"
        f"  Only in upstream:  {EXPECTED_AGENT_NAMES - declared}"
    )


def test_upstream_factories_importable() -> None:
    """Ensure each expected factory is reachable via tradingagents_cli.agents."""
    pytest.importorskip("langgraph")  # transitive dep
    pytest.importorskip("langchain_core")
    try:
        import tradingagents_cli.agents as agents_pkg
    except (ImportError, OSError):
        pytest.skip("upstream tradingagents_cli.agents has unmet dependencies in this env")
    missing = [name for name in EXPECTED_FACTORIES if not hasattr(agents_pkg, name)]
    assert not missing, (
        f"upstream tradingagents_cli.agents.* is missing factories we depend on: {missing}"
    )


def test_default_config_mapping_covers_all_agents() -> None:
    from tradingagents_cli.default_config import DEFAULT_CONFIG

    mapping = DEFAULT_CONFIG["agent_cli_mapping"]
    missing = EXPECTED_AGENT_NAMES - set(mapping.keys())
    assert not missing, f"DEFAULT_CONFIG agent_cli_mapping missing: {missing}"
