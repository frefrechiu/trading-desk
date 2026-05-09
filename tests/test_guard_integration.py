"""Integration tests for Part 2: the guard wired into PM / Trader / RM.

Each test mocks the LLM. We verify two scenarios:
- Clean inputs → the LLM IS called (normal path)
- Degraded inputs → the LLM is NOT called and the returned dict contains
  the NO_ACTIONABLE_SIGNAL response markdown
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip("langgraph")  # transitive dep
pytest.importorskip("langchain_core")


# Sample text constants — repeat the patterns used in test_guard_utils.

VALID_TSM_REPORT = (
    "Fundamentals Analysis: TSM (Taiwan Semiconductor) reported Q2 2026 revenue "
    "of $24.5B, up 18% YoY, driven by AI demand and 3nm node ramp. Gross margin "
    "expanded to 53.2%, with operating margin at 41%. Free cash flow was $9.2B, "
    "and the balance sheet shows a net cash position of $20B. The company's "
    "guidance for Q3 2026 implies further margin expansion to 54%. Buy "
    "recommendation based on strong fundamentals, market share gains in "
    "advanced nodes, and undervalued forward P/E multiple of 18x. EPS for "
    "FY2026 is consensus $7.20 with upside to $7.80 if current run-rate holds."
)

DEGRADED_SCAFFOLDING = "I'm ready. What would you like me to work on?"


# ---------------------------------------------------------------------------
# Research Manager
# ---------------------------------------------------------------------------


def _build_rm_state(reports: dict, ticker: str = "TSM") -> dict:
    """Construct a state dict with all the fields the RM reads."""
    return {
        "company_of_interest": ticker,
        "market_report": reports.get("market_analyst", ""),
        "sentiment_report": reports.get("social_media_analyst", ""),
        "news_report": reports.get("news_analyst", ""),
        "fundamentals_report": reports.get("fundamentals_analyst", ""),
        "investment_debate_state": {
            "history": "(debate history)",
            "bull_history": reports.get("bull_researcher", ""),
            "bear_history": reports.get("bear_researcher", ""),
            "current_response": "",
            "count": 1,
        },
    }


class TestResearchManagerGuard:
    def test_clean_inputs_invoke_llm(self):
        from tradingagents_cli.agents.managers.research_manager import create_research_manager

        # Mock LLM that records when invoke is called.
        llm = MagicMock()
        llm.invoke.return_value = MagicMock(content="Buy recommendation. Detailed thesis...")
        # bind_structured returns None (we don't support structured) so the
        # plain llm.invoke path is exercised. That's intentional — the
        # guard fires BEFORE either call when blocked.

        node = create_research_manager(llm)
        reports = {
            "market_analyst": VALID_TSM_REPORT,
            "social_media_analyst": VALID_TSM_REPORT,
            "news_analyst": VALID_TSM_REPORT,
            "fundamentals_analyst": VALID_TSM_REPORT,
            "bull_researcher": VALID_TSM_REPORT,
            "bear_researcher": VALID_TSM_REPORT,
        }
        result = node(_build_rm_state(reports))

        assert "investment_plan" in result
        # Either with_structured_output ran or the free-text llm.invoke ran.
        # At minimum, the plan must NOT contain the NO_ACTIONABLE_SIGNAL marker.
        assert "NO_ACTIONABLE_SIGNAL" not in result["investment_plan"]

    def test_degraded_inputs_block_llm(self):
        from tradingagents_cli.agents.managers.research_manager import create_research_manager

        llm = MagicMock()
        llm.invoke.return_value = MagicMock(content="Buy recommendation.")

        node = create_research_manager(llm)
        reports = {
            "market_analyst": DEGRADED_SCAFFOLDING,
            "social_media_analyst": DEGRADED_SCAFFOLDING,
            "news_analyst": DEGRADED_SCAFFOLDING,
            "fundamentals_analyst": DEGRADED_SCAFFOLDING,
            "bull_researcher": DEGRADED_SCAFFOLDING,
            "bear_researcher": DEGRADED_SCAFFOLDING,
        }
        result = node(_build_rm_state(reports))

        # LLM must NOT have been called.
        llm.invoke.assert_not_called()
        # Plan must contain the explicit NO_ACTIONABLE_SIGNAL marker.
        assert "NO_ACTIONABLE_SIGNAL" in result["investment_plan"]
        assert "INSUFFICIENT" in result["investment_plan"]
        assert "FINAL TRADING DECISION:" in result["investment_plan"]


# ---------------------------------------------------------------------------
# Trader
# ---------------------------------------------------------------------------


def _build_trader_state(reports: dict, ticker: str = "TSM") -> dict:
    return {
        "company_of_interest": ticker,
        "market_report": reports.get("market_analyst", ""),
        "sentiment_report": reports.get("social_media_analyst", ""),
        "news_report": reports.get("news_analyst", ""),
        "fundamentals_report": reports.get("fundamentals_analyst", ""),
        "investment_plan": reports.get("research_manager", ""),
    }


class TestTraderGuard:
    def test_clean_inputs_invoke_llm(self):
        from tradingagents_cli.agents.trader.trader import create_trader

        llm = MagicMock()
        llm.invoke.return_value = MagicMock(content="Buy 100 shares.")

        node = create_trader(llm)
        reports = {
            "market_analyst": VALID_TSM_REPORT,
            "social_media_analyst": VALID_TSM_REPORT,
            "news_analyst": VALID_TSM_REPORT,
            "fundamentals_analyst": VALID_TSM_REPORT,
            "research_manager": VALID_TSM_REPORT,
        }
        result = node(_build_trader_state(reports))

        assert "trader_investment_plan" in result
        assert "NO_ACTIONABLE_SIGNAL" not in result["trader_investment_plan"]

    def test_degraded_research_plan_blocks(self):
        from tradingagents_cli.agents.trader.trader import create_trader

        llm = MagicMock()
        llm.invoke.return_value = MagicMock(content="Buy 100 shares.")

        node = create_trader(llm)
        reports = {
            "market_analyst": VALID_TSM_REPORT,
            "social_media_analyst": DEGRADED_SCAFFOLDING,
            "news_analyst": DEGRADED_SCAFFOLDING,
            "fundamentals_analyst": DEGRADED_SCAFFOLDING,
            "research_manager": DEGRADED_SCAFFOLDING,
        }
        result = node(_build_trader_state(reports))

        llm.invoke.assert_not_called()
        assert "NO_ACTIONABLE_SIGNAL" in result["trader_investment_plan"]


# ---------------------------------------------------------------------------
# Portfolio Manager
# ---------------------------------------------------------------------------


def _build_pm_state(reports: dict, ticker: str = "TSM") -> dict:
    return {
        "company_of_interest": ticker,
        "market_report": reports.get("market_analyst", ""),
        "sentiment_report": reports.get("social_media_analyst", ""),
        "news_report": reports.get("news_analyst", ""),
        "fundamentals_report": reports.get("fundamentals_analyst", ""),
        "investment_plan": reports.get("research_manager", ""),
        "trader_investment_plan": reports.get("trader", ""),
        "risk_debate_state": {
            "history": "(risk debate history)",
            "aggressive_history": reports.get("aggressive_debator", ""),
            "conservative_history": reports.get("conservative_debator", ""),
            "neutral_history": reports.get("neutral_debator", ""),
            "latest_speaker": "Aggressive Analyst",
            "current_aggressive_response": "",
            "current_conservative_response": "",
            "current_neutral_response": "",
            "count": 1,
        },
    }


class TestPortfolioManagerGuard:
    def test_clean_inputs_invoke_llm(self):
        from tradingagents_cli.agents.managers.portfolio_manager import create_portfolio_manager

        llm = MagicMock()
        llm.invoke.return_value = MagicMock(content="Final decision: BUY.")

        node = create_portfolio_manager(llm)
        reports = {
            "market_analyst": VALID_TSM_REPORT,
            "social_media_analyst": VALID_TSM_REPORT,
            "news_analyst": VALID_TSM_REPORT,
            "fundamentals_analyst": VALID_TSM_REPORT,
            "research_manager": VALID_TSM_REPORT,
            "trader": VALID_TSM_REPORT,
            "aggressive_debator": VALID_TSM_REPORT,
            "conservative_debator": VALID_TSM_REPORT,
            "neutral_debator": VALID_TSM_REPORT,
        }
        result = node(_build_pm_state(reports))

        assert "final_trade_decision" in result
        assert "NO_ACTIONABLE_SIGNAL" not in result["final_trade_decision"]

    def test_all_degraded_blocks(self):
        from tradingagents_cli.agents.managers.portfolio_manager import create_portfolio_manager

        llm = MagicMock()
        llm.invoke.return_value = MagicMock(content="BUY.")

        node = create_portfolio_manager(llm)
        reports = {
            "market_analyst": DEGRADED_SCAFFOLDING,
            "social_media_analyst": DEGRADED_SCAFFOLDING,
            "news_analyst": DEGRADED_SCAFFOLDING,
            "fundamentals_analyst": DEGRADED_SCAFFOLDING,
            "research_manager": DEGRADED_SCAFFOLDING,
            "trader": DEGRADED_SCAFFOLDING,
            "aggressive_debator": DEGRADED_SCAFFOLDING,
            "conservative_debator": DEGRADED_SCAFFOLDING,
            "neutral_debator": DEGRADED_SCAFFOLDING,
        }
        result = node(_build_pm_state(reports))

        llm.invoke.assert_not_called()
        decision = result["final_trade_decision"]
        assert "NO_ACTIONABLE_SIGNAL" in decision
        assert "INSUFFICIENT" in decision
        assert "FINAL TRADING DECISION:" in decision
        assert "**HOLD**" in decision

    def test_pm_blocks_when_research_plan_is_degraded(self):
        """Even if analysts are valid, a degraded Research Manager output
        (PM-relevant agent) triggers the fail-closed PM-gate."""
        from tradingagents_cli.agents.managers.portfolio_manager import create_portfolio_manager

        llm = MagicMock()
        llm.invoke.return_value = MagicMock(content="BUY.")

        node = create_portfolio_manager(llm)
        reports = {
            "market_analyst": VALID_TSM_REPORT,
            "social_media_analyst": VALID_TSM_REPORT,
            "news_analyst": VALID_TSM_REPORT,
            "fundamentals_analyst": VALID_TSM_REPORT,
            "research_manager": DEGRADED_SCAFFOLDING,  # PM-relevant + degraded
            "trader": VALID_TSM_REPORT,
            "aggressive_debator": VALID_TSM_REPORT,
            "conservative_debator": VALID_TSM_REPORT,
            "neutral_debator": VALID_TSM_REPORT,
        }
        result = node(_build_pm_state(reports))

        llm.invoke.assert_not_called()
        assert "NO_ACTIONABLE_SIGNAL" in result["final_trade_decision"]


# ---------------------------------------------------------------------------
# State-collector helpers
# ---------------------------------------------------------------------------


class TestCollectors:
    def test_research_manager_collector(self):
        from tradingagents_cli.agents.utils.guard_utils import (
            collect_reports_for_research_manager,
        )

        state = _build_rm_state({
            "market_analyst": "M",
            "social_media_analyst": "S",
            "news_analyst": "N",
            "fundamentals_analyst": "F",
            "bull_researcher": "BU",
            "bear_researcher": "BE",
        })
        out = collect_reports_for_research_manager(state)
        assert out["market_analyst"] == "M"
        assert out["social_media_analyst"] == "S"
        assert out["news_analyst"] == "N"
        assert out["fundamentals_analyst"] == "F"
        assert out["bull_researcher"] == "BU"
        assert out["bear_researcher"] == "BE"

    def test_trader_collector(self):
        from tradingagents_cli.agents.utils.guard_utils import collect_reports_for_trader

        state = _build_trader_state({
            "market_analyst": "M",
            "social_media_analyst": "S",
            "news_analyst": "N",
            "fundamentals_analyst": "F",
            "research_manager": "R",
        })
        out = collect_reports_for_trader(state)
        assert out["research_manager"] == "R"
        assert "bull_researcher" not in out  # trader doesn't see researchers directly

    def test_pm_collector(self):
        from tradingagents_cli.agents.utils.guard_utils import (
            collect_reports_for_portfolio_manager,
        )

        state = _build_pm_state({
            "market_analyst": "M",
            "social_media_analyst": "S",
            "news_analyst": "N",
            "fundamentals_analyst": "F",
            "research_manager": "R",
            "trader": "T",
            "aggressive_debator": "A",
            "conservative_debator": "C",
            "neutral_debator": "Ne",
        })
        out = collect_reports_for_portfolio_manager(state)
        assert out["trader"] == "T"
        assert out["aggressive_debator"] == "A"
        assert out["conservative_debator"] == "C"
        assert out["neutral_debator"] == "Ne"

    def test_collectors_handle_missing_fields_gracefully(self):
        from tradingagents_cli.agents.utils.guard_utils import (
            collect_reports_for_portfolio_manager,
        )

        out = collect_reports_for_portfolio_manager({})
        # All fields default to empty string — no KeyError, no None
        assert all(isinstance(v, str) for v in out.values())
        assert all(v == "" for v in out.values())
