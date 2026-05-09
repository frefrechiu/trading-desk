"""Portfolio Manager: synthesises the risk-analyst debate into the final decision.

Uses LangChain's ``with_structured_output`` so the LLM produces a typed
``PortfolioDecision`` directly, in a single call.  The result is rendered
back to markdown for storage in ``final_trade_decision`` so memory log,
CLI display, and saved reports continue to consume the same shape they do
today.  When a provider does not expose structured output, the agent falls
back gracefully to free-text generation.

Per Part 2: a quality guard runs BEFORE the LLM call. If upstream evidence
(analysts, research plan, trader proposal, risk debate) is degraded, the
agent returns the ``NO_ACTIONABLE_SIGNAL`` markdown response instead of
letting the LLM emit a confident BUY/SELL on garbage inputs.
"""

from __future__ import annotations

import logging

from tradingagents_cli.agents.schemas import PortfolioDecision, render_pm_decision
from tradingagents_cli.agents.utils.agent_utils import (
    build_instrument_context,
    get_language_instruction,
)
from tradingagents_cli.agents.utils.guard_utils import (
    collect_reports_for_portfolio_manager,
    guard_check,
)
from tradingagents_cli.agents.utils.structured import (
    bind_structured,
    invoke_structured_or_freetext,
)

logger = logging.getLogger(__name__)


def create_portfolio_manager(llm):
    structured_llm = bind_structured(llm, PortfolioDecision, "Portfolio Manager")

    def portfolio_manager_node(state) -> dict:
        ticker = state.get("company_of_interest", "")

        # Evidence Quality Guard (Part 2): the PM is the LAST chance to refuse
        # a directional call. If upstream evidence is degraded the LLM should
        # NOT be allowed to invent a BUY/SELL — return NO_ACTIONABLE_SIGNAL.
        upstream = collect_reports_for_portfolio_manager(state)
        blocked, blocked_response = guard_check(upstream, ticker)
        if blocked:
            logger.warning(
                "Portfolio Manager: evidence guard blocked — returning "
                "NO_ACTIONABLE_SIGNAL for %s", ticker,
            )
            risk_debate_state = state["risk_debate_state"]
            new_risk_debate_state = {
                "judge_decision": blocked_response,
                "history": risk_debate_state["history"],
                "aggressive_history": risk_debate_state["aggressive_history"],
                "conservative_history": risk_debate_state["conservative_history"],
                "neutral_history": risk_debate_state["neutral_history"],
                "latest_speaker": "Judge",
                "current_aggressive_response": risk_debate_state["current_aggressive_response"],
                "current_conservative_response": risk_debate_state["current_conservative_response"],
                "current_neutral_response": risk_debate_state["current_neutral_response"],
                "count": risk_debate_state["count"],
            }
            return {
                "risk_debate_state": new_risk_debate_state,
                "final_trade_decision": blocked_response,
            }

        instrument_context = build_instrument_context(ticker)

        history = state["risk_debate_state"]["history"]
        risk_debate_state = state["risk_debate_state"]
        research_plan = state["investment_plan"]
        trader_plan = state["trader_investment_plan"]

        past_context = state.get("past_context", "")
        lessons_line = (
            f"- Lessons from prior decisions and outcomes:\n{past_context}\n"
            if past_context
            else ""
        )

        prompt = f"""As the Portfolio Manager, synthesize the risk analysts' debate and deliver the final trading decision.

{instrument_context}

---

**Rating Scale** (use exactly one):
- **Buy**: Strong conviction to enter or add to position
- **Overweight**: Favorable outlook, gradually increase exposure
- **Hold**: Maintain current position, no action needed
- **Underweight**: Reduce exposure, take partial profits
- **Sell**: Exit position or avoid entry

**Context:**
- Research Manager's investment plan: **{research_plan}**
- Trader's transaction proposal: **{trader_plan}**
{lessons_line}
**Risk Analysts Debate History:**
{history}

---

Be decisive and ground every conclusion in specific evidence from the analysts.{get_language_instruction()}"""

        final_trade_decision = invoke_structured_or_freetext(
            structured_llm,
            llm,
            prompt,
            render_pm_decision,
            "Portfolio Manager",
        )

        new_risk_debate_state = {
            "judge_decision": final_trade_decision,
            "history": risk_debate_state["history"],
            "aggressive_history": risk_debate_state["aggressive_history"],
            "conservative_history": risk_debate_state["conservative_history"],
            "neutral_history": risk_debate_state["neutral_history"],
            "latest_speaker": "Judge",
            "current_aggressive_response": risk_debate_state["current_aggressive_response"],
            "current_conservative_response": risk_debate_state["current_conservative_response"],
            "current_neutral_response": risk_debate_state["current_neutral_response"],
            "count": risk_debate_state["count"],
        }

        return {
            "risk_debate_state": new_risk_debate_state,
            "final_trade_decision": final_trade_decision,
        }

    return portfolio_manager_node
