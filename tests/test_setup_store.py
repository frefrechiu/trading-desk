"""User config + credentials env file persistence (spec §6.2/§6.4)."""

import json
import os
from pathlib import Path

import pytest

from trading_cli.setup import store


class TestPaths:
    def test_home_honors_env_override(self, tmp_path, monkeypatch) -> None:
        monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path / "custom"))
        assert store.tradingagents_home() == tmp_path / "custom"
        assert store.user_config_path().name == "config.json"
        assert store.env_file_path().name == "credentials.env"

    def test_home_defaults_under_user_home(self, monkeypatch) -> None:
        monkeypatch.delenv("TRADINGAGENTS_HOME", raising=False)
        assert store.tradingagents_home() == Path.home() / ".tradingagents"


class TestUserConfig:
    def test_missing_config_returns_none(self) -> None:
        assert store.load_user_config() is None

    def test_roundtrip(self) -> None:
        path = store.write_user_config({"llm_provider": "cli", "quick_think_cli": "claude"})
        assert path == store.user_config_path()
        assert store.load_user_config() == {
            "llm_provider": "cli", "quick_think_cli": "claude",
        }

    def test_rewrite_preserves_unknown_keys(self) -> None:
        store.write_user_config({"llm_provider": "cli", "custom_note": "keep me"})
        store.write_user_config({"llm_provider": "anthropic"})
        cfg = store.load_user_config()
        assert cfg["llm_provider"] == "anthropic"
        assert cfg["custom_note"] == "keep me"

    def test_corrupt_config_raises_json_error(self) -> None:
        store.user_config_path().parent.mkdir(parents=True, exist_ok=True)
        store.user_config_path().write_text("{not json", encoding="utf-8")
        with pytest.raises(json.JSONDecodeError):
            store.load_user_config()

    def test_write_over_corrupt_config_backs_it_up(self) -> None:
        store.user_config_path().parent.mkdir(parents=True, exist_ok=True)
        store.user_config_path().write_text("{not json", encoding="utf-8")
        store.write_user_config({"llm_provider": "cli"})
        backup = store.user_config_path().with_suffix(".json.bak")
        assert backup.read_text(encoding="utf-8") == "{not json"
        assert store.load_user_config() == {"llm_provider": "cli"}


class TestEnvFile:
    def test_parse_skips_comments_blanks_and_handles_crlf(self) -> None:
        text = "# comment\r\n\r\nOPENAI_API_KEY=sk-test\r\nBROKEN LINE\nA=b=c\n"
        parsed = store.parse_env_file(text)
        assert parsed == {"OPENAI_API_KEY": "sk-test", "A": "b=c"}

    def test_load_env_file_fills_only_gaps(self, monkeypatch) -> None:
        store.write_env_entry("SETUPTEST_NEW", "from-file")
        store.write_env_entry("SETUPTEST_EXISTING", "from-file")
        monkeypatch.setenv("SETUPTEST_EXISTING", "from-env")
        monkeypatch.delenv("SETUPTEST_NEW", raising=False)
        applied = store.load_env_file()
        assert applied == 1
        assert os.environ["SETUPTEST_NEW"] == "from-file"
        assert os.environ["SETUPTEST_EXISTING"] == "from-env"
        os.environ.pop("SETUPTEST_NEW", None)

    def test_load_env_file_missing_is_zero(self) -> None:
        assert store.load_env_file() == 0

    def test_write_env_entry_replaces_existing_var(self) -> None:
        store.write_env_entry("ANTHROPIC_API_KEY", "old")
        store.write_env_entry("ANTHROPIC_API_KEY", "new")
        text = store.env_file_path().read_text(encoding="utf-8")
        assert text.count("ANTHROPIC_API_KEY=") == 1
        assert "ANTHROPIC_API_KEY=new" in text
        assert "old" not in text
