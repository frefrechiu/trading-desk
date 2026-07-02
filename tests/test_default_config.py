"""Default config must not reference the retired gemini CLI (spec §4.3)."""

from tradingagents_cli.default_config import DEFAULT_CONFIG


class TestDefaultProviders:
    def test_no_gemini_in_default_agent_mapping(self) -> None:
        mapping = DEFAULT_CONFIG["agent_cli_mapping"]
        assert "gemini" not in set(mapping.values())

    def test_former_gemini_agents_now_codex(self) -> None:
        mapping = DEFAULT_CONFIG["agent_cli_mapping"]
        for agent in ("news_analyst", "social_media_analyst",
                      "bear_researcher", "aggressive_debator"):
            assert mapping[agent] == "codex", agent

    def test_quick_think_cli_is_codex(self) -> None:
        assert DEFAULT_CONFIG["quick_think_cli"] == "codex"

    def test_model_diversity_between_opposing_roles(self) -> None:
        mapping = DEFAULT_CONFIG["agent_cli_mapping"]
        assert mapping["bull_researcher"] != mapping["bear_researcher"]
        assert mapping["aggressive_debator"] != mapping["conservative_debator"]
