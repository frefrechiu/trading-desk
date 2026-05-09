"""Pydantic v2 validation for the CLI-dispatch slice of the TradingAgents config.

The Literal types make typo-driven mis-routing impossible: a wrong CLI name
or a wrong agent name in ``agent_cli_mapping`` raises ``ValidationError`` at
load time with a clear message, before any subprocess is spawned.

Per debate gate (§A6 corrected): missing agent entries are a HARD ERROR by
default. Set ``agent_cli_mapping_strict=False`` to opt out — the run will
then log a banner-style warning and fall back to ``deep_think_cli``.
"""

from __future__ import annotations

from typing import Literal, get_args

from pydantic import BaseModel, Field, model_validator

# The canonical agent set — these are the upstream factory names from
# tradingagents_cli/agents/ (NOT the spec's simplified names). See README
# "Agent → CLI mapping" for the spec→upstream rename table.
AgentName = Literal[
    "fundamentals_analyst",
    "market_analyst",
    "news_analyst",
    "social_media_analyst",
    "bull_researcher",
    "bear_researcher",
    "research_manager",
    "trader",
    "aggressive_debator",
    "conservative_debator",
    "neutral_debator",
    "portfolio_manager",
]

CliName = Literal["claude", "codex", "gemini"]


class AppConfig(BaseModel):
    """Validated subset of the TradingAgents config relevant to CLI dispatch."""

    llm_provider: str = "cli"
    deep_think_cli: CliName = "claude"
    quick_think_cli: CliName = "gemini"
    deep_timeout: int = Field(600, ge=30, le=3600)
    quick_timeout: int = Field(180, ge=30, le=3600)
    agent_cli_mapping: dict[AgentName, CliName]
    agent_cli_mapping_strict: bool = True

    @model_validator(mode="after")
    def _validate_agent_coverage(self) -> "AppConfig":
        expected = set(get_args(AgentName))
        provided = set(self.agent_cli_mapping.keys())
        missing = expected - provided
        if missing and self.agent_cli_mapping_strict:
            raise ValueError(
                "agent_cli_mapping is missing required entries: "
                f"{sorted(missing)}. Either add them, or set "
                "agent_cli_mapping_strict=False to allow fallback to deep_think_cli."
            )
        return self
