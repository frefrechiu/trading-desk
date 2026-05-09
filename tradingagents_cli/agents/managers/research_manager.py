"""Research Manager: turns the bull/bear debate into a structured investment plan for the trader."""

from __future__ import annotations

import logging

from tradingagents_cli.agents.schemas import ResearchPlan, render_research_plan
from tradingagents_cli.agents.utils.agent_utils import build_instrument_context
from tradingagents_cli.agents.utils.guard_utils import (
    collect_reports_for_research_manager,
    guard_check,
)
from tradingagents_cli.agents.utils.structured import (
    bind_structured,
    invoke_structured_or_freetext,
)

logger = logging.getLogger(__name__)


def create_research_manager(llm):
    structured_llm = bind_structured(llm, ResearchPlan, "Research Manager")

    def research_manager_node(state) -> dict:
        ticker = state.get("company_of_interest", "")

        # Evidence Quality Guard (Part 2): if upstream analyst + bull/bear
        # outputs are degraded, refuse to synthesize a directional plan.
        # Returning the NO_ACTIONABLE_SIGNAL markdown HERE means the Trader
        # and Portfolio Manager downstream see explicit "INSUFFICIENT" text
        # — they can refuse cleanly instead of inventing a thesis from
        # scaffolding noise.
        upstream = collect_reports_for_research_manager(state)
        blocked, blocked_response = guard_check(upstream, ticker)
        if blocked:
            logger.warning(
                "Research Manager: evidence guard blocked — returning "
                "NO_ACTIONABLE_SIGNAL for %s", ticker,
            )
            investment_debate_state = state["investment_debate_state"]
            new_state = {
                "judge_decision": blocked_response,
                "history": investment_debate_state.get("history", ""),
                "bear_history": investment_debate_state.get("bear_history", ""),
                "bull_history": investment_debate_state.get("bull_history", ""),
                "current_response": blocked_response,
                "count": investment_debate_state["count"],
            }
            return {
                "investment_debate_state": new_state,
                "investment_plan": blocked_response,
            }

        instrument_context = build_instrument_context(ticker)
        history = state["investment_debate_state"].get("history", "")

        investment_debate_state = state["investment_debate_state"]

        prompt = f"""As the Research Manager and debate facilitator, your role is to critically evaluate this round of debate and deliver a clear, actionable investment plan for the trader.

{instrument_context}

---

**Rating Scale** (use exactly one):
- **Buy**: Strong conviction in the bull thesis; recommend taking or growing the position
- **Overweight**: Constructive view; recommend gradually increasing exposure
- **Hold**: Balanced view; recommend maintaining the current position
- **Underweight**: Cautious view; recommend trimming exposure
- **Sell**: Strong conviction in the bear thesis; recommend exiting or avoiding the position

Commit to a clear stance whenever the debate's strongest arguments warrant one; reserve Hold for situations where the evidence on both sides is genuinely balanced.

---

**Debate History:**
{history}"""

        investment_plan = invoke_structured_or_freetext(
            structured_llm,
            llm,
            prompt,
            render_research_plan,
            "Research Manager",
        )

        new_investment_debate_state = {
            "judge_decision": investment_plan,
            "history": investment_debate_state.get("history", ""),
            "bear_history": investment_debate_state.get("bear_history", ""),
            "bull_history": investment_debate_state.get("bull_history", ""),
            "current_response": investment_plan,
            "count": investment_debate_state["count"],
        }

        return {
            "investment_debate_state": new_investment_debate_state,
            "investment_plan": investment_plan,
        }

    return research_manager_node
