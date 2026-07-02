from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from tradingagents_cli.agents.utils.agent_utils import (
    build_instrument_context,
    get_indicators,
    get_language_instruction,
    get_stock_data,
)
from tradingagents_cli.dataflows.config import get_config
from tradingagents_cli.prompts import load_prompt


def create_market_analyst(llm):

    def market_analyst_node(state):
        current_date = state["trade_date"]
        instrument_context = build_instrument_context(state["company_of_interest"])

        tools = [
            get_stock_data,
            get_indicators,
        ]

        system_message = (
            load_prompt("analysts/market.md").render() + get_language_instruction()
        )

        prompt = ChatPromptTemplate.from_messages(
            [
                # The collaboration preamble keeps its {tool_names} /
                # {system_message} / {current_date} / {instrument_context}
                # holes for ChatPromptTemplate's partial() below.
                ("system", load_prompt("analysts/collaboration.md").body),
                MessagesPlaceholder(variable_name="messages"),
            ]
        )

        prompt = prompt.partial(system_message=system_message)
        prompt = prompt.partial(tool_names=", ".join([tool.name for tool in tools]))
        prompt = prompt.partial(current_date=current_date)
        prompt = prompt.partial(instrument_context=instrument_context)

        chain = prompt | llm.bind_tools(tools)

        result = chain.invoke(state["messages"])

        report = ""

        if len(result.tool_calls) == 0:
            report = result.content

        return {
            "messages": [result],
            "market_report": report,
        }

    return market_analyst_node
