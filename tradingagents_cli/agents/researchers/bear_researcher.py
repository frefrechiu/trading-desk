

from tradingagents_cli.agents.utils.guard_utils import should_abstain_from_research
from tradingagents_cli.prompts import load_prompt


def create_bear_researcher(llm):
    def bear_node(state) -> dict:
        investment_debate_state = state["investment_debate_state"]
        history = investment_debate_state.get("history", "")
        bear_history = investment_debate_state.get("bear_history", "")

        current_response = investment_debate_state.get("current_response", "")
        market_research_report = state["market_report"]
        sentiment_report = state["sentiment_report"]
        news_report = state["news_report"]
        fundamentals_report = state["fundamentals_report"]

        # Guard: check for degraded upstream inputs (scaffolding text)
        reports = {
            "market": market_research_report,
            "sentiment": sentiment_report,
            "news": news_report,
            "fundamentals": fundamentals_report,
        }
        if should_abstain_from_research(reports):
            # Structured abstention — explicit and machine-readable so the
            # downstream guard's `looks_like_abstention` flags it cleanly
            # (process-quality HIGH, evidence-quality ZERO) rather than
            # mistaking it for scaffolding (process-quality LOW).
            argument = (
                "Bear Analyst: ABSTAIN\n"
                "Status: DATA UNAVAILABLE — analyst abstains.\n"
                "Reason: Upstream analyst reports lack ticker-specific evidence "
                "sufficient for a bear thesis.\n"
                "Action: Awaiting valid analyst inputs before forming a directional view."
            )
        else:
            prompt = load_prompt("researchers/bear.md").render(
                market_research_report=market_research_report,
                sentiment_report=sentiment_report,
                news_report=news_report,
                fundamentals_report=fundamentals_report,
                history=history,
                current_response=current_response,
            )
            response = llm.invoke(prompt)
            argument = f"Bear Analyst: {response.content}"

        new_investment_debate_state = {
            "history": history + "\n" + argument,
            "bear_history": bear_history + "\n" + argument,
            "bull_history": investment_debate_state.get("bull_history", ""),
            "current_response": argument,
            "count": investment_debate_state["count"] + 1,
        }

        return {"investment_debate_state": new_investment_debate_state}

    return bear_node
