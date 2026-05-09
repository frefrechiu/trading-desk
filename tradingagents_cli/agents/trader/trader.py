"""Trader: turns the Research Manager's investment plan into a concrete transaction proposal."""

from __future__ import annotations

import functools
import logging

from langchain_core.messages import AIMessage

from tradingagents_cli.agents.schemas import TraderProposal, render_trader_proposal
from tradingagents_cli.agents.utils.agent_utils import build_instrument_context
from tradingagents_cli.agents.utils.guard_utils import (
    collect_reports_for_trader,
    guard_check,
)
from tradingagents_cli.agents.utils.structured import (
    bind_structured,
    invoke_structured_or_freetext,
)

logger = logging.getLogger(__name__)


def create_trader(llm):
    structured_llm = bind_structured(llm, TraderProposal, "Trader")

    def trader_node(state, name):
        company_name = state["company_of_interest"]

        # Evidence Quality Guard (Part 2): if the Research Manager's plan
        # OR the upstream analyst reports are degraded, refuse to invent
        # a transaction proposal. Returning the NO_ACTIONABLE_SIGNAL
        # markdown lets the Portfolio Manager see "the trader couldn't
        # commit because evidence is insufficient" instead of inheriting
        # a hallucinated trade.
        upstream = collect_reports_for_trader(state)
        blocked, blocked_response = guard_check(upstream, company_name)
        if blocked:
            logger.warning(
                "Trader: evidence guard blocked — returning "
                "NO_ACTIONABLE_SIGNAL for %s", company_name,
            )
            return {
                "messages": [AIMessage(content=blocked_response)],
                "trader_investment_plan": blocked_response,
                "sender": name,
            }

        instrument_context = build_instrument_context(company_name)
        investment_plan = state["investment_plan"]

        messages = [
            {
                "role": "system",
                "content": (
                    "You are a trading agent analyzing market data to make investment decisions. "
                    "Based on your analysis, provide a specific recommendation to buy, sell, or hold. "
                    "Anchor your reasoning in the analysts' reports and the research plan."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Based on a comprehensive analysis by a team of analysts, here is an investment "
                    f"plan tailored for {company_name}. {instrument_context} This plan incorporates "
                    f"insights from current technical market trends, macroeconomic indicators, and "
                    f"social media sentiment. Use this plan as a foundation for evaluating your next "
                    f"trading decision.\n\nProposed Investment Plan: {investment_plan}\n\n"
                    f"Leverage these insights to make an informed and strategic decision."
                ),
            },
        ]

        trader_plan = invoke_structured_or_freetext(
            structured_llm,
            llm,
            messages,
            render_trader_proposal,
            "Trader",
        )

        return {
            "messages": [AIMessage(content=trader_plan)],
            "trader_investment_plan": trader_plan,
            "sender": name,
        }

    return functools.partial(trader_node, name="Trader")
