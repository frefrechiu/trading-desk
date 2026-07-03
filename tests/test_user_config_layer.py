"""User-config precedence, env-file startup load, first-run offer (spec §6.2/§6.7)."""

import json
import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from trading_cli.doctor import CheckRow, HealthResult
from trading_cli.main import _load_config, cli
from trading_cli.setup import store


@pytest.fixture
def workdir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _write_user_config(cfg: dict) -> None:
    store.user_config_path().parent.mkdir(parents=True, exist_ok=True)
    store.user_config_path().write_text(json.dumps(cfg), encoding="utf-8")


FULL_MAPPING = {
    "fundamentals_analyst": "claude", "market_analyst": "claude",
    "news_analyst": "claude", "social_media_analyst": "claude",
    "bull_researcher": "claude", "bear_researcher": "claude",
    "research_manager": "claude", "trader": "claude",
    "aggressive_debator": "claude", "conservative_debator": "claude",
    "neutral_debator": "claude", "portfolio_manager": "claude",
}


class TestPrecedence:
    def test_user_config_overlays_defaults(self) -> None:
        _write_user_config({"quick_think_cli": "claude",
                            "agent_cli_mapping": FULL_MAPPING})
        cfg = _load_config(None)
        assert cfg["quick_think_cli"] == "claude"
        assert cfg["deep_think_cli"] == "claude"  # untouched default

    def test_explicit_config_beats_user_config(self, tmp_path: Path) -> None:
        _write_user_config({"quick_think_cli": "claude",
                            "agent_cli_mapping": FULL_MAPPING})
        explicit = tmp_path / "explicit.json"
        explicit.write_text(json.dumps({"quick_think_cli": "codex"}),
                            encoding="utf-8")
        cfg = _load_config(explicit)
        assert cfg["quick_think_cli"] == "codex"
        assert cfg["agent_cli_mapping"] == FULL_MAPPING  # user layer still under

    def test_no_user_config_skips_layer(self) -> None:
        _write_user_config({"quick_think_cli": "claude",
                            "agent_cli_mapping": FULL_MAPPING})
        cfg = _load_config(None, use_user_config=False)
        assert cfg["quick_think_cli"] == "codex"  # built-in default


class TestEnvFileStartup:
    def test_cli_group_loads_env_file(self, monkeypatch) -> None:
        store.write_env_entry("SETUPTEST_STARTUP", "loaded")
        monkeypatch.delenv("SETUPTEST_STARTUP", raising=False)
        runner = CliRunner()
        with patch("trading_cli.main.run_doctor", return_value=([], [])), \
             patch("trading_cli.main.pdf_backend_checks", return_value=[]):
            runner.invoke(cli, ["doctor"])
        assert os.environ.get("SETUPTEST_STARTUP") == "loaded"
        os.environ.pop("SETUPTEST_STARTUP", None)


def _tty(monkeypatch, value: bool) -> None:
    monkeypatch.setattr("trading_cli.main._is_interactive", lambda: value)


class TestFirstRunOffer:
    def _run_analyze(self, extra=(), input_text=None):
        runner = CliRunner()

        def graph_ok(config, ticker, trade_date, progress, ctx):
            return ({"final_trade_decision": f"HOLD — fine for {ticker}."}, None)

        with patch("trading_cli.main._run_graph", graph_ok), \
             patch("trading_cli.main.run_canary",
                   side_effect=lambda names, timeout_s=60.0: [
                       CheckRow(n, HealthResult.OK, "stub")
                       for n in sorted(set(names))]):
            return runner.invoke(
                cli, ["analyze", "MU", "--date", "2026-07-03", *extra],
                input=input_text)

    def test_offer_shown_on_tty_without_config(self, workdir, monkeypatch) -> None:
        _tty(monkeypatch, True)
        wizard = MagicMock(return_value=0)
        with patch("trading_cli.setup.wizard.run_wizard", wizard):
            result = self._run_analyze(input_text="y\n")
        assert "run setup now" in result.output.lower()
        wizard.assert_called_once()

    def test_offer_declined_proceeds_with_defaults(self, workdir, monkeypatch) -> None:
        _tty(monkeypatch, True)
        result = self._run_analyze(input_text="n\n")
        assert result.exit_code == 0, result.output

    def test_no_offer_when_not_tty(self, workdir, monkeypatch) -> None:
        _tty(monkeypatch, False)
        result = self._run_analyze()
        assert "run setup now" not in result.output.lower()
        assert result.exit_code == 0, result.output

    def test_no_offer_when_config_exists(self, workdir, monkeypatch) -> None:
        _tty(monkeypatch, True)
        _write_user_config({"agent_cli_mapping": FULL_MAPPING})
        result = self._run_analyze()
        assert "run setup now" not in result.output.lower()

    def test_no_offer_with_no_user_config_flag(self, workdir, monkeypatch) -> None:
        _tty(monkeypatch, True)
        result = self._run_analyze(extra=["--no-user-config"])
        assert "run setup now" not in result.output.lower()
