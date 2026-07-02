"""Provider error classification and retry policy.

Root-cause regression for the empty-MU-report incident: gemini's Antigravity
eligibility error was classified as a generic ``CliExitError`` and retried
three times before aborting the graph.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from tradingagents_cli.llm.invoker import (
    CliAuthError,
    CliError,
    CliExitError,
    CliIneligibleError,
    CliInvoker,
    CliNotFoundError,
    CliRateLimitError,
    _classify_stderr,
    redact_secrets,
)

# Verbatim shape of the observed gemini failure (result.json of the MU run).
ANTIGRAVITY_STDERR = (
    "Code Assist for individuals. To continue using Gemini, please migrate "
    "to the Antigravity suite of products: https://antigravity.google\n"
    "    at throwIneligibleOrProjectIdError (file:///C:/Users/x/gemini-cli/...)"
)


def _mock_popen(stdout: str = "", stderr: str = "", returncode: int = 0) -> MagicMock:
    proc = MagicMock()
    proc.returncode = returncode
    proc.communicate.return_value = (stdout, stderr)
    return proc


class TestClassification:
    @pytest.mark.parametrize(
        ("stderr", "expected"),
        [
            (ANTIGRAVITY_STDERR, CliIneligibleError),
            ("account is ineligible for this API", CliIneligibleError),
            ("unknown option '--skip-trust'", CliIneligibleError),
            ("401 unauthorized", CliAuthError),
            ("please login first", CliAuthError),
            ("429 too many requests", CliRateLimitError),
            ("segfault in provider", CliExitError),
        ],
    )
    def test_stderr_classification(self, stderr: str, expected: type) -> None:
        assert _classify_stderr(stderr) is expected


class TestNonTransientNoRetry:
    def test_eligibility_error_executes_exactly_once(self) -> None:
        """The MU-run bug: this used to run three times with backoff."""
        sleep = MagicMock()
        invoker = CliInvoker(
            cli="gemini", timeout_s=5, max_retries=3, sleep_fn=sleep,
            agent_label="news_analyst",
        )
        with patch(
            "tradingagents_cli.llm.invoker.subprocess.Popen",
            return_value=_mock_popen(stderr=ANTIGRAVITY_STDERR, returncode=1),
        ) as popen:
            with pytest.raises(CliIneligibleError) as excinfo:
                invoker.run(["gemini", "-p", "x"], "x")
        assert popen.call_count == 1, "non-transient errors must not be retried"
        assert sleep.call_count == 0
        # Structured context for the failure report.
        assert excinfo.value.cli == "gemini"
        assert excinfo.value.agent == "news_analyst"
        assert "migrate" in str(excinfo.value)

    def test_missing_executable_not_retried(self) -> None:
        sleep = MagicMock()
        invoker = CliInvoker(cli="gemini", timeout_s=5, max_retries=3, sleep_fn=sleep)
        with patch(
            "tradingagents_cli.llm.invoker.subprocess.Popen",
            side_effect=FileNotFoundError("gemini.cmd not found"),
        ) as popen:
            with pytest.raises(CliNotFoundError):
                invoker.run(["gemini"], "x")
        assert popen.call_count == 1
        assert sleep.call_count == 0

    def test_transient_exit_error_still_retried(self) -> None:
        """Regression guard: generic failures keep the 3-attempt policy."""
        sleep = MagicMock()
        invoker = CliInvoker(
            cli="claude", timeout_s=5, max_retries=3,
            backoff_seq=(1, 2, 3), sleep_fn=sleep, rng=lambda: 0.0,
        )
        with patch(
            "tradingagents_cli.llm.invoker.subprocess.Popen",
            return_value=_mock_popen(stderr="segfault", returncode=1),
        ) as popen:
            with pytest.raises(CliExitError):
                invoker.run(["claude"], "x")
        assert popen.call_count == 3
        assert sleep.call_count == 2

    def test_transient_rate_limit_retry_then_success(self) -> None:
        sleep = MagicMock()
        invoker = CliInvoker(
            cli="claude", timeout_s=5, max_retries=3,
            backoff_seq=(1, 2, 3), sleep_fn=sleep, rng=lambda: 0.0,
        )
        results = [
            _mock_popen(stderr="429 rate limit", returncode=1),
            _mock_popen(stdout="recovered\n"),
        ]
        with patch(
            "tradingagents_cli.llm.invoker.subprocess.Popen", side_effect=results,
        ):
            assert invoker.run(["claude"], "x") == "recovered"
        assert sleep.call_count == 1


class TestSecretRedaction:
    def test_redacts_credential_shapes(self) -> None:
        text = (
            "request failed: api_key=sk-abc123def456 rejected; "
            "header Authorization: Bearer xyzzy-token-98765 expired"
        )
        redacted = redact_secrets(text)
        assert "sk-abc123def456" not in redacted
        assert "[REDACTED]" in redacted
        assert "request failed" in redacted

    def test_error_message_from_stderr_is_redacted(self) -> None:
        invoker = CliInvoker(cli="claude", timeout_s=5, max_retries=1)
        with patch(
            "tradingagents_cli.llm.invoker.subprocess.Popen",
            return_value=_mock_popen(
                stderr="denied for api_key=sk-verysecretvalue123", returncode=1
            ),
        ):
            with pytest.raises(CliError) as excinfo:
                invoker.run(["claude"], "x")
        assert "sk-verysecretvalue123" not in str(excinfo.value)
        assert "[REDACTED]" in str(excinfo.value)


@pytest.mark.integration
class TestFakeCliReproduction:
    def test_gemini_eligibility_exit_through_real_subprocess(
        self, with_fake_cli, monkeypatch, tmp_path
    ) -> None:
        """Full pipeline repro: fake gemini exits 1 with the Antigravity text
        before any agent output is produced — one attempt, classified
        non-retryable, provider context attached."""
        import json as json_mod

        from tradingagents_cli.llm.cli_llm import GeminiCLILLM

        fixture = tmp_path / "fail.json"
        fixture.write_text(
            json_mod.dumps(
                {"stdout": "", "stderr": ANTIGRAVITY_STDERR, "exit_code": 1}
            ),
            encoding="utf-8",
        )
        monkeypatch.setenv("FAKE_CLI_FIXTURE", str(fixture))

        wrapper = GeminiCLILLM(log_dir=str(tmp_path / "logs"))
        args = wrapper._build_args("hello")
        sleep = MagicMock()
        invoker = CliInvoker(
            cli="gemini", timeout_s=30, max_retries=3, sleep_fn=sleep,
            agent_label="news_analyst",
        )
        with pytest.raises(CliIneligibleError) as excinfo:
            invoker.run(args, "hello")
        assert sleep.call_count == 0, "eligibility failure must execute once"
        assert excinfo.value.cli == "gemini"
