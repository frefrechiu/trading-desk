"""Provider readiness probes for the setup wizard (spec §5.2/§6.1)."""

from unittest.mock import MagicMock, patch

from trading_cli.doctor import CheckRow, HealthResult
from trading_cli.setup import probes


def _row(name, status, detail=""):
    return CheckRow(name, status, detail)


class TestProbeCli:
    def test_not_installed(self) -> None:
        with patch("trading_cli.setup.probes.health_check",
                   return_value=_row("gemini", HealthResult.NOT_FOUND, "not on PATH")):
            st = probes.probe_cli("gemini")
        assert st.installed is False
        assert st.responding is False
        assert st.needs_login is False

    def test_responding(self) -> None:
        with patch("trading_cli.setup.probes.health_check",
                   return_value=_row("claude", HealthResult.OK, "/bin/claude")), \
             patch("trading_cli.setup.probes.canary_check",
                   return_value=_row("claude", HealthResult.OK, "responded (2 chars)")):
            st = probes.probe_cli("claude")
        assert st.installed and st.responding and not st.needs_login

    def test_auth_failure_classified_as_needs_login(self) -> None:
        detail = "codex exit 1: Not authenticated. please login to continue"
        with patch("trading_cli.setup.probes.health_check",
                   return_value=_row("codex", HealthResult.OK, "/bin/codex")), \
             patch("trading_cli.setup.probes.canary_check",
                   return_value=_row("codex", HealthResult.ERROR, detail)):
            st = probes.probe_cli("codex")
        assert st.installed and not st.responding and st.needs_login

    def test_other_failure_not_login(self) -> None:
        with patch("trading_cli.setup.probes.health_check",
                   return_value=_row("gemini", HealthResult.OK, "/bin/gemini")), \
             patch("trading_cli.setup.probes.canary_check",
                   return_value=_row("gemini", HealthResult.ERROR,
                                     "gemini exit 1: migrate to the Antigravity suite")):
            st = probes.probe_cli("gemini")
        assert st.installed and not st.responding and not st.needs_login

    def test_probe_clis_covers_all_three(self) -> None:
        with patch("trading_cli.setup.probes.health_check",
                   side_effect=lambda n, timeout_s=5.0: _row(n, HealthResult.NOT_FOUND, "x")):
            statuses = probes.probe_clis()
        assert [s.name for s in statuses] == ["claude", "codex", "gemini"]


class TestLaunchLogin:
    def test_launch_uses_inherited_stdio(self) -> None:
        with patch("trading_cli.setup.probes.shutil.which", return_value="C:/x/claude.cmd"), \
             patch("trading_cli.setup.probes.subprocess.call", return_value=0) as call:
            rc = probes.launch_login("claude")
        assert rc == 0
        args = call.call_args[0][0]
        assert args == ["C:/x/claude.cmd", "/login"]
        assert "stdout" not in call.call_args.kwargs
        assert "creationflags" not in call.call_args.kwargs

    def test_missing_executable_returns_minus_one(self) -> None:
        with patch("trading_cli.setup.probes.shutil.which", return_value=None):
            assert probes.launch_login("codex") == -1

    def test_login_args_table(self) -> None:
        assert probes.LOGIN_ARGS["claude"] == ["/login"]
        assert probes.LOGIN_ARGS["codex"] == ["login"]
        assert probes.LOGIN_ARGS["gemini"] == []


class TestApiTables:
    def test_key_env_names(self) -> None:
        assert probes.API_KEY_ENV["openai"] == "OPENAI_API_KEY"
        assert probes.API_KEY_ENV["anthropic"] == "ANTHROPIC_API_KEY"
        assert probes.API_KEY_ENV["google"] == "GOOGLE_API_KEY"
        assert probes.API_KEY_ENV["qwen"] == "DASHSCOPE_API_KEY"
        assert probes.API_KEY_ENV["glm"] == "ZHIPU_API_KEY"
        assert probes.API_KEY_ENV["ollama"] is None
        assert probes.API_KEY_ENV["azure"] == "AZURE_OPENAI_API_KEY"

    def test_sdk_modules_cover_all_providers(self) -> None:
        for provider in probes.API_KEY_ENV:
            assert probes.SDK_MODULES[provider].startswith("langchain_")


class TestValidateApiLive:
    def test_sdk_missing(self) -> None:
        with patch("trading_cli.setup.probes.importlib.util.find_spec", return_value=None):
            row = probes.validate_api_live("anthropic", "claude-opus-4-6")
        assert row.status == HealthResult.ERROR
        assert row.detail.startswith("sdk missing")
        assert "trading-cli[api]" in row.detail

    def test_live_ok(self) -> None:
        llm = MagicMock()
        llm.invoke.return_value = MagicMock(content="OK")
        client = MagicMock()
        client.get_llm.return_value = llm
        with patch("trading_cli.setup.probes.importlib.util.find_spec", return_value=object()), \
             patch("tradingagents_cli.llm_clients.create_llm_client", return_value=client):
            row = probes.validate_api_live("openai", "gpt-5.4-mini")
        assert row.status == HealthResult.OK

    def test_live_failure_never_raises(self) -> None:
        with patch("trading_cli.setup.probes.importlib.util.find_spec", return_value=object()), \
             patch("tradingagents_cli.llm_clients.create_llm_client",
                   side_effect=RuntimeError("401 unauthorized")):
            row = probes.validate_api_live("openai", "gpt-5.4-mini")
        assert row.status == HealthResult.ERROR
        assert "401" in row.detail
