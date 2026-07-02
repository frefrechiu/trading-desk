"""Non-interactive `trading-cli setup` and the config builders (spec §5.1)."""

from unittest.mock import patch

from click.testing import CliRunner

from trading_cli.doctor import CheckRow, HealthResult
from trading_cli.main import cli
from trading_cli.setup import store
from trading_cli.setup.wizard import (
    AGENT_KEYS,
    build_api_config,
    build_cli_config,
    default_models,
)


class TestBuilders:
    def test_cli_simple_maps_all_agents(self) -> None:
        cfg = build_cli_config("claude", "claude")
        assert cfg["llm_provider"] == "cli"
        assert cfg["quick_think_cli"] == "claude"
        assert cfg["deep_think_cli"] == "claude"
        assert set(cfg["agent_cli_mapping"]) == set(AGENT_KEYS)
        assert set(cfg["agent_cli_mapping"].values()) == {"claude"}

    def test_cli_advanced_splits_deep_agents(self) -> None:
        cfg = build_cli_config("codex", "claude")
        mapping = cfg["agent_cli_mapping"]
        assert mapping["research_manager"] == "claude"
        assert mapping["portfolio_manager"] == "claude"
        assert mapping["market_analyst"] == "codex"

    def test_api_config(self) -> None:
        cfg = build_api_config("anthropic", "claude-sonnet-4-6", "claude-opus-4-6")
        assert cfg["llm_provider"] == "anthropic"
        assert cfg["quick_think_llm"] == "claude-sonnet-4-6"
        assert cfg["deep_think_llm"] == "claude-opus-4-6"
        assert "backend_url" not in cfg
        assert "agent_cli_mapping" not in cfg

    def test_api_config_with_base_url(self) -> None:
        cfg = build_api_config("ollama", "qwen3:latest", "qwen3:latest",
                               base_url="http://localhost:11434/v1")
        assert cfg["backend_url"] == "http://localhost:11434/v1"

    def test_default_models_from_catalog_and_without(self) -> None:
        quick, deep = default_models("anthropic")
        assert quick == "claude-sonnet-4-6" and deep == "claude-opus-4-6"
        assert default_models("openrouter") == (None, None)
        assert default_models("azure") == (None, None)


def _ok_row(name):
    return CheckRow(name, HealthResult.OK, "responded (2 chars)")


class TestNonInteractiveCliMode:
    def test_writes_config_after_verify(self) -> None:
        runner = CliRunner()
        with patch("trading_cli.setup.wizard.canary_check",
                   side_effect=lambda n, timeout_s=30.0: _ok_row(n)):
            result = runner.invoke(cli, ["setup", "--mode", "cli",
                                         "--provider", "claude", "--yes"])
        assert result.exit_code == 0, result.output
        saved = store.load_user_config()
        assert saved["llm_provider"] == "cli"
        assert saved["quick_think_cli"] == "claude"

    def test_verify_failure_exits_one_writes_nothing(self) -> None:
        runner = CliRunner()
        with patch("trading_cli.setup.wizard.canary_check",
                   return_value=CheckRow("claude", HealthResult.ERROR,
                                         "claude exit 1: please login")):
            result = runner.invoke(cli, ["setup", "--mode", "cli",
                                         "--provider", "claude", "--yes"])
        assert result.exit_code == 1
        assert store.load_user_config() is None

    def test_no_verify_skips_canary(self) -> None:
        runner = CliRunner()
        with patch("trading_cli.setup.wizard.canary_check") as canary:
            result = runner.invoke(cli, ["setup", "--mode", "cli",
                                         "--provider", "codex", "--yes",
                                         "--no-verify"])
        assert result.exit_code == 0, result.output
        canary.assert_not_called()
        assert store.load_user_config()["quick_think_cli"] == "codex"


class TestNonInteractiveApiMode:
    def test_api_defaults_from_catalog(self, monkeypatch) -> None:
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
        runner = CliRunner()
        with patch("trading_cli.setup.wizard.validate_api_live",
                   return_value=_ok_row("anthropic")):
            result = runner.invoke(cli, ["setup", "--mode", "api",
                                         "--provider", "anthropic", "--yes"])
        assert result.exit_code == 0, result.output
        saved = store.load_user_config()
        assert saved["llm_provider"] == "anthropic"
        assert saved["quick_think_llm"] == "claude-sonnet-4-6"
        assert saved["deep_think_llm"] == "claude-opus-4-6"

    def test_api_without_catalog_requires_models(self) -> None:
        runner = CliRunner()
        result = runner.invoke(cli, ["setup", "--mode", "api",
                                     "--provider", "openrouter", "--yes",
                                     "--no-verify"])
        assert result.exit_code == 2
        assert "--quick-model" in result.output

    def test_api_missing_key_env_fails_with_hint(self, monkeypatch) -> None:
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        runner = CliRunner()
        result = runner.invoke(cli, ["setup", "--mode", "api",
                                     "--provider", "anthropic", "--yes",
                                     "--no-verify"])
        assert result.exit_code == 1
        assert "ANTHROPIC_API_KEY" in result.output

    def test_api_key_env_flag_reads_alternate_var(self, monkeypatch) -> None:
        monkeypatch.setenv("MY_COMPANY_KEY", "sk-corp")
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        runner = CliRunner()
        result = runner.invoke(cli, ["setup", "--mode", "api",
                                     "--provider", "anthropic",
                                     "--api-key-env", "MY_COMPANY_KEY",
                                     "--yes", "--no-verify"])
        assert result.exit_code == 0, result.output
        text = store.env_file_path().read_text(encoding="utf-8")
        assert "ANTHROPIC_API_KEY=sk-corp" in text
