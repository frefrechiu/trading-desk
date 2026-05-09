# TradingAgents/graph/setup.py
#
# FORK NOTE: This file is patched from upstream to support per-agent CLI
# dispatch via an optional `llm_registry` dict + `agent_cli_mapping`. When
# both are None (default), behaviour is bit-exact to upstream.

from typing import Any, Dict, Optional

from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import ToolNode

from tradingagents_cli.agents import *
from tradingagents_cli.agents.utils.agent_states import AgentState

from .conditional_logic import ConditionalLogic


class GraphSetup:
    """Handles the setup and configuration of the agent graph."""

    def __init__(
        self,
        quick_thinking_llm: Any,
        deep_thinking_llm: Any,
        tool_nodes: Dict[str, ToolNode],
        conditional_logic: ConditionalLogic,
        llm_registry: Optional[Dict[str, Any]] = None,
        agent_cli_mapping: Optional[Dict[str, str]] = None,
    ):
        """Initialize with required components.

        ``llm_registry`` and ``agent_cli_mapping`` are an optional pair: when
        both are set, each agent factory receives a CLI-specific LLM picked
        via the mapping. Otherwise the legacy quick/deep dichotomy is used.
        """
        self.quick_thinking_llm = quick_thinking_llm
        self.deep_thinking_llm = deep_thinking_llm
        self.tool_nodes = tool_nodes
        self.conditional_logic = conditional_logic
        self.llm_registry = llm_registry
        self.agent_cli_mapping = agent_cli_mapping or {}

    def _llm_for(self, agent_name: str, default_llm: Any) -> Any:
        """Resolve the LLM for ``agent_name``.

        Priority:
        1. ``llm_registry[agent_cli_mapping[agent_name]]`` if both available
           and ``agent_name`` is mapped — this is the per-agent override.
        2. ``default_llm`` — upstream's quick/deep choice (when no mapping is
           set for this agent or no registry was built at all).

        Per spec §4.3 ("Never silently switch CLIs"), if ``agent_name`` IS
        mapped but the mapped CLI is not in the registry, raise loudly
        instead of falling back. This indicates a config/registry mismatch
        the user must fix consciously.
        """
        if self.llm_registry and agent_name in self.agent_cli_mapping:
            cli_name = self.agent_cli_mapping[agent_name]
            base = self.llm_registry.get(cli_name)
            if base is None:
                raise RuntimeError(
                    f"agent_cli_mapping[{agent_name!r}] = {cli_name!r}, but "
                    f"{cli_name!r} is not in the LLM registry. Available CLIs: "
                    f"{sorted(self.llm_registry.keys())}. Fix the config or "
                    "registry — falling back silently would violate §4.3."
                )
            # Re-instantiate with agent_label set so the logger tags this call.
            if hasattr(base, "cli_name") and hasattr(base, "agent_label"):
                cls = type(base)
                return cls(
                    model=getattr(base, "model", None),
                    timeout=getattr(base, "timeout", 600),
                    log_dir=getattr(base, "log_dir", "logs"),
                    stdin_threshold=getattr(base, "stdin_threshold", 7000),
                    agent_label=agent_name,
                )
            return base
        return default_llm

    def setup_graph(
        self, selected_analysts=["market", "social", "news", "fundamentals"]
    ):
        """Set up and compile the agent workflow graph.

        Args:
            selected_analysts (list): List of analyst types to include. Options are:
                - "market": Market analyst
                - "social": Social media analyst
                - "news": News analyst
                - "fundamentals": Fundamentals analyst
        """
        if len(selected_analysts) == 0:
            raise ValueError("Trading Agents Graph Setup Error: no analysts selected!")

        # Create analyst nodes
        analyst_nodes = {}
        delete_nodes = {}
        tool_nodes = {}

        if "market" in selected_analysts:
            analyst_nodes["market"] = create_market_analyst(
                self._llm_for("market_analyst", self.quick_thinking_llm)
            )
            delete_nodes["market"] = create_msg_delete()
            tool_nodes["market"] = self.tool_nodes["market"]

        if "social" in selected_analysts:
            analyst_nodes["social"] = create_social_media_analyst(
                self._llm_for("social_media_analyst", self.quick_thinking_llm)
            )
            delete_nodes["social"] = create_msg_delete()
            tool_nodes["social"] = self.tool_nodes["social"]

        if "news" in selected_analysts:
            analyst_nodes["news"] = create_news_analyst(
                self._llm_for("news_analyst", self.quick_thinking_llm)
            )
            delete_nodes["news"] = create_msg_delete()
            tool_nodes["news"] = self.tool_nodes["news"]

        if "fundamentals" in selected_analysts:
            analyst_nodes["fundamentals"] = create_fundamentals_analyst(
                self._llm_for("fundamentals_analyst", self.quick_thinking_llm)
            )
            delete_nodes["fundamentals"] = create_msg_delete()
            tool_nodes["fundamentals"] = self.tool_nodes["fundamentals"]

        # Create researcher and manager nodes
        bull_researcher_node = create_bull_researcher(
            self._llm_for("bull_researcher", self.quick_thinking_llm)
        )
        bear_researcher_node = create_bear_researcher(
            self._llm_for("bear_researcher", self.quick_thinking_llm)
        )
        research_manager_node = create_research_manager(
            self._llm_for("research_manager", self.deep_thinking_llm)
        )
        trader_node = create_trader(
            self._llm_for("trader", self.quick_thinking_llm)
        )

        # Create risk analysis nodes
        aggressive_analyst = create_aggressive_debator(
            self._llm_for("aggressive_debator", self.quick_thinking_llm)
        )
        neutral_analyst = create_neutral_debator(
            self._llm_for("neutral_debator", self.quick_thinking_llm)
        )
        conservative_analyst = create_conservative_debator(
            self._llm_for("conservative_debator", self.quick_thinking_llm)
        )
        portfolio_manager_node = create_portfolio_manager(
            self._llm_for("portfolio_manager", self.deep_thinking_llm)
        )

        # Create workflow
        workflow = StateGraph(AgentState)

        # Add analyst nodes to the graph
        for analyst_type, node in analyst_nodes.items():
            workflow.add_node(f"{analyst_type.capitalize()} Analyst", node)
            workflow.add_node(
                f"Msg Clear {analyst_type.capitalize()}", delete_nodes[analyst_type]
            )
            workflow.add_node(f"tools_{analyst_type}", tool_nodes[analyst_type])

        # Add other nodes
        workflow.add_node("Bull Researcher", bull_researcher_node)
        workflow.add_node("Bear Researcher", bear_researcher_node)
        workflow.add_node("Research Manager", research_manager_node)
        workflow.add_node("Trader", trader_node)
        workflow.add_node("Aggressive Analyst", aggressive_analyst)
        workflow.add_node("Neutral Analyst", neutral_analyst)
        workflow.add_node("Conservative Analyst", conservative_analyst)
        workflow.add_node("Portfolio Manager", portfolio_manager_node)

        # Define edges
        # Start with the first analyst
        first_analyst = selected_analysts[0]
        workflow.add_edge(START, f"{first_analyst.capitalize()} Analyst")

        # Connect analysts in sequence
        for i, analyst_type in enumerate(selected_analysts):
            current_analyst = f"{analyst_type.capitalize()} Analyst"
            current_tools = f"tools_{analyst_type}"
            current_clear = f"Msg Clear {analyst_type.capitalize()}"

            # Add conditional edges for current analyst
            workflow.add_conditional_edges(
                current_analyst,
                getattr(self.conditional_logic, f"should_continue_{analyst_type}"),
                [current_tools, current_clear],
            )
            workflow.add_edge(current_tools, current_analyst)

            # Connect to next analyst or to Bull Researcher if this is the last analyst
            if i < len(selected_analysts) - 1:
                next_analyst = f"{selected_analysts[i+1].capitalize()} Analyst"
                workflow.add_edge(current_clear, next_analyst)
            else:
                workflow.add_edge(current_clear, "Bull Researcher")

        # Add remaining edges
        workflow.add_conditional_edges(
            "Bull Researcher",
            self.conditional_logic.should_continue_debate,
            {
                "Bear Researcher": "Bear Researcher",
                "Research Manager": "Research Manager",
            },
        )
        workflow.add_conditional_edges(
            "Bear Researcher",
            self.conditional_logic.should_continue_debate,
            {
                "Bull Researcher": "Bull Researcher",
                "Research Manager": "Research Manager",
            },
        )
        workflow.add_edge("Research Manager", "Trader")
        workflow.add_edge("Trader", "Aggressive Analyst")
        workflow.add_conditional_edges(
            "Aggressive Analyst",
            self.conditional_logic.should_continue_risk_analysis,
            {
                "Conservative Analyst": "Conservative Analyst",
                "Portfolio Manager": "Portfolio Manager",
            },
        )
        workflow.add_conditional_edges(
            "Conservative Analyst",
            self.conditional_logic.should_continue_risk_analysis,
            {
                "Neutral Analyst": "Neutral Analyst",
                "Portfolio Manager": "Portfolio Manager",
            },
        )
        workflow.add_conditional_edges(
            "Neutral Analyst",
            self.conditional_logic.should_continue_risk_analysis,
            {
                "Aggressive Analyst": "Aggressive Analyst",
                "Portfolio Manager": "Portfolio Manager",
            },
        )

        workflow.add_edge("Portfolio Manager", END)

        return workflow
