from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from tradingagents_cli.agents.utils.agent_utils import build_instrument_context, get_language_instruction, get_news
from tradingagents_cli.dataflows.config import get_config
from tradingagents_cli.prompts import load_prompt


def create_social_media_analyst(llm):
    def social_media_analyst_node(state):
        current_date = state["trade_date"]
        instrument_context = build_instrument_context(state["company_of_interest"])

        tools = [
            get_news,
        ]

        system_message = (
            load_prompt("analysts/social.md").render() + get_language_instruction()
        )

        prompt = ChatPromptTemplate.from_messages(
            [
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
            "sentiment_report": report,
        }

    return social_media_analyst_node
