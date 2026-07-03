"""Interactive wizard flows driven via CliRunner stdin (spec §5.2)."""

import os
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from trading_cli.doctor import CheckRow, HealthResult
from trading_cli.main import cli
from trading_cli.setup import store
from trading_cli.setup.probes import ProviderStatus


@pytest.fixture(autouse=True)
def _no_real_anthropic_key(monkeypatch):
    """A developer's real key would divert the wizard's 'keep it?' branch."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    yield
    os.environ.pop("ANTHROPIC_API_KEY", None)  # wizard setdefaults it


def _statuses(claude="ok", codex="ok", gemini="ok"):
    def one(name, state):
        if state == "ok":
            return ProviderStatus(name, True, True, False, "responded")
        if state == "login":
            return ProviderStatus(name, True, False, True, f"{name} exit 1: please login")
        return ProviderStatus(name, False, False, False, "not on PATH")
    return [one("claude", claude), one("codex", codex), one("gemini", gemini)]


def _ok_row(name):
    return CheckRow(name, HealthResult.OK, "responded (2 chars)")


def _invoke(args, input_text, probes_seq=None, canary_ok=True):
    runner = CliRunner()
    probes_effect = probes_seq or [_statuses(), _statuses(), _statuses()]
    with patch("trading_cli.setup.wizard.probe_clis", side_effect=probes_effect), \
         patch("trading_cli.setup.wizard.canary_check",
               side_effect=lambda n, timeout_s=30.0: _ok_row(n) if canary_ok
               else CheckRow(n, HealthResult.ERROR, "boom")), \
         patch("trading_cli.setup.wizard.launch_login", return_value=0) as login, \
         patch("trading_cli.setup.wizard.validate_api_live",
               return_value=_ok_row("api")), \
         patch("trading_cli.main._is_interactive", return_value=True):
        result = runner.invoke(cli, args, input=input_text)
    return result, login


class TestCliModeWizard:
    def test_simple_happy_path(self) -> None:
        # mode 1 → pick provider 1 (claude) → no advanced → confirm save
        result, _ = _invoke(["setup"], "1\n1\nn\ny\n")
        assert result.exit_code == 0, result.output
        saved = store.load_user_config()
        assert saved["llm_provider"] == "cli"
        assert set(saved["agent_cli_mapping"].values()) == {"claude"}

    def test_advanced_quick_deep_split(self) -> None:
        # mode 1 → provider 2 (codex) → advanced yes → quick 2 → deep 1 → save
        result, _ = _invoke(["setup"], "1\n2\ny\n2\n1\ny\n")
        assert result.exit_code == 0, result.output
        saved = store.load_user_config()
        assert saved["quick_think_cli"] == "codex"
        assert saved["deep_think_cli"] == "claude"
        assert saved["agent_cli_mapping"]["portfolio_manager"] == "claude"
        assert saved["agent_cli_mapping"]["market_analyst"] == "codex"

    def test_l_login_reprobes_then_select(self) -> None:
        # first probe: codex needs login; after L 2, second probe: all ok
        seq = [_statuses(codex="login"), _statuses()]
        result, login = _invoke(["setup"], "1\nl 2\n2\nn\ny\n", probes_seq=seq)
        assert result.exit_code == 0, result.output
        login.assert_called_once_with("codex")
        assert store.load_user_config()["quick_think_cli"] == "codex"

    def test_quit_writes_nothing(self) -> None:
        result, _ = _invoke(["setup"], "1\nq\n")
        assert result.exit_code == 1
        assert "nothing was changed" in result.output.lower()
        assert store.load_user_config() is None

    def test_declined_summary_writes_nothing(self) -> None:
        result, _ = _invoke(["setup"], "1\n1\nn\nn\n")
        assert result.exit_code == 1
        assert store.load_user_config() is None


class TestApiModeWizard:
    def test_api_happy_path_stores_key_and_models(self) -> None:
        # mode 2 → provider 2 (anthropic) → paste key → no advanced → save
        result, _ = _invoke(["setup"], "2\n2\nsk-test-123\nn\ny\n")
        assert result.exit_code == 0, result.output
        saved = store.load_user_config()
        assert saved["llm_provider"] == "anthropic"
        assert saved["quick_think_llm"] == "claude-sonnet-4-6"
        text = store.env_file_path().read_text(encoding="utf-8")
        assert "ANTHROPIC_API_KEY=sk-test-123" in text
        assert "sk-test-123" not in result.output  # masked input never echoed

    def test_api_key_never_in_config_json(self) -> None:
        _invoke(["setup"], "2\n2\nsk-secret\nn\ny\n")
        raw = store.user_config_path().read_text(encoding="utf-8")
        assert "sk-secret" not in raw
