"""Unit tests for the invoker layer: sanitizer, CircuitBreaker, CliInvoker."""

from __future__ import annotations

import time
from unittest.mock import MagicMock, patch

import pytest

from tradingagents_cli.llm.invoker import (
    BOM,
    CircuitBreaker,
    CliAuthError,
    CliEmptyOutputError,
    CliExitError,
    CliInvoker,
    CliRateLimitError,
    CliTimeoutError,
    CliUnavailableError,
    sanitize_output,
)


# ---------------------------------------------------------------------------
# sanitize_output
# ---------------------------------------------------------------------------


class TestSanitizeOutput:
    def test_empty(self) -> None:
        assert sanitize_output("") == ""
        assert sanitize_output(None) == ""  # type: ignore[arg-type]

    def test_strips_bom(self) -> None:
        assert sanitize_output(BOM + "hello") == "hello"

    def test_strips_think_block(self) -> None:
        text = "before <think>secret reasoning\nmulti-line</think> after"
        assert sanitize_output(text) == "before  after"

    def test_strips_csi_ansi(self) -> None:
        # SGR + cursor + clear screen
        text = "\x1b[31mred\x1b[0m\x1b[2J\x1b[Hgreen"
        assert sanitize_output(text) == "redgreen"

    def test_strips_osc_ansi_bel_terminator(self) -> None:
        # OSC sequence with BEL (\x07) terminator must be fully consumed,
        # not just the introducer. Review finding I2: previously the regex
        # stripped only ESC ] and left "0;title\x07" in the output.
        text = "\x1b]0;title\x07hello"
        assert sanitize_output(text) == "hello"

    def test_strips_osc_ansi_st_terminator(self) -> None:
        # OSC can also be terminated by ST (ESC \).
        text = "\x1b]2;window-title\x1b\\hello"
        assert sanitize_output(text) == "hello"

    def test_strips_unterminated_osc_introducer(self) -> None:
        # Review finding N2: when the subprocess is killed mid-output, an
        # OSC sequence may arrive without its BEL/ST terminator. OSC_RE
        # won't match; ANSI_RE's `]`-inclusive single-byte branch consumes
        # the bare `\x1b]` introducer so the ESC control byte never leaks
        # into the LLM output. Params survive as best-effort plain text.
        text = "\x1b]0;truncated_title"
        out = sanitize_output(text)
        assert "\x1b" not in out
        assert "truncated_title" in out

    def test_strips_unicode_spinner_prefix(self) -> None:
        text = "⠙ Loading...\nActual response"
        out = sanitize_output(text)
        assert "Actual response" in out
        # Unicode spinner is gone
        assert "⠙" not in out

    def test_combined(self) -> None:
        text = BOM + "\x1b[31m<think>x</think>response with trailing\n"
        assert sanitize_output(text) == "response with trailing"


# ---------------------------------------------------------------------------
# CircuitBreaker
# ---------------------------------------------------------------------------


class TestCircuitBreaker:
    def test_starts_closed(self) -> None:
        b = CircuitBreaker()
        b.check("claude")  # no raise
        assert not b.is_open("claude")

    def test_opens_after_threshold(self) -> None:
        b = CircuitBreaker(failure_threshold=3, recovery_seconds=120)
        b.record_failure("claude")
        b.record_failure("claude")
        b.record_failure("claude")
        assert b.is_open("claude")
        with pytest.raises(CliUnavailableError, match="claude circuit open"):
            b.check("claude")

    def test_record_success_resets(self) -> None:
        b = CircuitBreaker(failure_threshold=3)
        b.record_failure("claude")
        b.record_failure("claude")
        b.record_success("claude")
        b.record_failure("claude")  # only count is 1 again
        assert not b.is_open("claude")

    def test_recovers_after_timeout(self) -> None:
        b = CircuitBreaker(failure_threshold=2, recovery_seconds=0)
        b.record_failure("claude")
        b.record_failure("claude")
        # recovery_seconds=0 means immediate half-open
        b.check("claude")  # should NOT raise — clears the breaker
        assert not b.is_open("claude")

    def test_isolates_per_cli(self) -> None:
        b = CircuitBreaker(failure_threshold=2)
        b.record_failure("claude")
        b.record_failure("claude")
        assert b.is_open("claude")
        # gemini is independent
        b.check("gemini")
        assert not b.is_open("gemini")


# ---------------------------------------------------------------------------
# CliInvoker — mocked subprocess
# ---------------------------------------------------------------------------


def _mock_popen(stdout: str = "", stderr: str = "", returncode: int = 0,
                 raise_timeout: bool = False) -> MagicMock:
    """Construct a Popen mock that returns the given (stdout, stderr, rc)."""
    proc = MagicMock()
    proc.returncode = returncode
    if raise_timeout:
        import subprocess as sp

        proc.communicate.side_effect = sp.TimeoutExpired(cmd="x", timeout=1)
    else:
        proc.communicate.return_value = (stdout, stderr)
    proc.send_signal = MagicMock()
    proc.terminate = MagicMock()
    proc.kill = MagicMock()
    proc.wait = MagicMock()
    return proc


class TestCliInvoker:
    def test_success(self) -> None:
        invoker = CliInvoker(cli="claude", timeout_s=5, max_retries=1)
        with patch(
            "tradingagents_cli.llm.invoker.subprocess.Popen",
            return_value=_mock_popen(stdout="hello world\n"),
        ):
            out = invoker.run(["claude", "-p", "hi"], "hi")
        assert out == "hello world"

    def test_empty_output_retried(self) -> None:
        sleep = MagicMock()
        invoker = CliInvoker(
            cli="claude", timeout_s=5, max_retries=3,
            backoff_seq=(1, 2, 3), sleep_fn=sleep, rng=lambda: 0.5,
        )
        # All attempts return empty.
        with patch(
            "tradingagents_cli.llm.invoker.subprocess.Popen",
            return_value=_mock_popen(stdout=""),
        ):
            with pytest.raises(CliEmptyOutputError):
                invoker.run(["claude"], "x")
        # Two sleeps for attempts 0 and 1 (third raises).
        assert sleep.call_count == 2

    def test_auth_error_no_retry(self) -> None:
        sleep = MagicMock()
        invoker = CliInvoker(cli="claude", timeout_s=5, max_retries=3, sleep_fn=sleep)
        with patch(
            "tradingagents_cli.llm.invoker.subprocess.Popen",
            return_value=_mock_popen(stdout="", stderr="401 unauthorized", returncode=1),
        ):
            with pytest.raises(CliAuthError):
                invoker.run(["claude"], "x")
        assert sleep.call_count == 0  # NO retries

    def test_rate_limit_retried_then_succeeds(self) -> None:
        sleep = MagicMock()
        invoker = CliInvoker(
            cli="claude", timeout_s=5, max_retries=3,
            backoff_seq=(1, 2, 3), sleep_fn=sleep, rng=lambda: 0.0,
        )

        # First call: rate-limited, second: ok.
        call_results = [
            _mock_popen(stdout="", stderr="429 rate limit exceeded", returncode=1),
            _mock_popen(stdout="success\n", stderr="", returncode=0),
        ]
        with patch(
            "tradingagents_cli.llm.invoker.subprocess.Popen",
            side_effect=call_results,
        ):
            out = invoker.run(["claude"], "x")
        assert out == "success"
        assert sleep.call_count == 1

    def test_backoff_sequence_with_jitter(self) -> None:
        sleep = MagicMock()
        # rng returns 0.5 — jitter factor = 0.85 + 0.15 = 1.0
        invoker = CliInvoker(
            cli="claude", timeout_s=5, max_retries=3,
            backoff_seq=(2, 8, 30), sleep_fn=sleep, rng=lambda: 0.5,
        )
        with patch(
            "tradingagents_cli.llm.invoker.subprocess.Popen",
            return_value=_mock_popen(stdout="", stderr="429 rate limit", returncode=1),
        ):
            with pytest.raises(CliRateLimitError):
                invoker.run(["claude"], "x")
        # Two sleeps before the third attempt raises. Each is base * 1.0 (rng=0.5).
        sleeps = [c.args[0] for c in sleep.call_args_list]
        assert pytest.approx(sleeps[0], rel=1e-6) == 2.0
        assert pytest.approx(sleeps[1], rel=1e-6) == 8.0

    def test_jitter_varies(self) -> None:
        sleep = MagicMock()
        # rng=0.0 -> factor 0.85; rng=1.0 -> factor 1.15
        invoker_low = CliInvoker(cli="x", timeout_s=5, max_retries=2,
                                  backoff_seq=(10,), sleep_fn=sleep, rng=lambda: 0.0)
        with patch(
            "tradingagents_cli.llm.invoker.subprocess.Popen",
            return_value=_mock_popen(stdout="", stderr="429", returncode=1),
        ):
            with pytest.raises(CliRateLimitError):
                invoker_low.run(["x"], "p")
        assert pytest.approx(sleep.call_args_list[0].args[0], rel=1e-6) == 8.5

    def test_timeout_raises_and_kills(self) -> None:
        invoker = CliInvoker(cli="claude", timeout_s=1, max_retries=1)
        proc_mock = _mock_popen(raise_timeout=True)
        with patch("tradingagents_cli.llm.invoker.subprocess.Popen", return_value=proc_mock):
            with pytest.raises(CliTimeoutError):
                invoker.run(["claude"], "x")
        # On Windows, send_signal is called with CTRL_BREAK_EVENT;
        # on POSIX, terminate() is called. At least one cleanup call happens.
        assert proc_mock.send_signal.called or proc_mock.terminate.called

    def test_breaker_trips_after_max_failures(self) -> None:
        breaker = CircuitBreaker(failure_threshold=2)
        invoker = CliInvoker(
            cli="claude", timeout_s=5, max_retries=1,
            sleep_fn=MagicMock(), breaker=breaker,
        )
        # Two single-attempt failures → breaker trips → third call CliUnavailableError
        with patch(
            "tradingagents_cli.llm.invoker.subprocess.Popen",
            return_value=_mock_popen(stdout="", stderr="boom", returncode=1),
        ):
            with pytest.raises(CliExitError):
                invoker.run(["claude"], "x")
            with pytest.raises(CliExitError):
                invoker.run(["claude"], "x")
            with pytest.raises(CliUnavailableError):
                invoker.run(["claude"], "x")

    def test_long_prompt_uses_stdin(self) -> None:
        invoker = CliInvoker(
            cli="claude", timeout_s=5, max_retries=1, stdin_threshold=100,
        )
        proc = _mock_popen(stdout="ok\n")
        with patch("tradingagents_cli.llm.invoker.subprocess.Popen", return_value=proc) as popen:
            invoker.run(["claude"], "x" * 200)
        kwargs = popen.call_args.kwargs
        # stdin must be a PIPE (not DEVNULL) when prompt exceeds threshold
        import subprocess as sp
        assert kwargs["stdin"] == sp.PIPE
        # And communicate() got input=
        proc.communicate.assert_called_once()
        assert proc.communicate.call_args.kwargs["input"] == "x" * 200

    def test_short_prompt_uses_devnull_stdin(self) -> None:
        invoker = CliInvoker(
            cli="claude", timeout_s=5, max_retries=1, stdin_threshold=10000,
        )
        proc = _mock_popen(stdout="ok\n")
        with patch("tradingagents_cli.llm.invoker.subprocess.Popen", return_value=proc) as popen:
            invoker.run(["claude"], "tiny")
        import subprocess as sp
        assert popen.call_args.kwargs["stdin"] == sp.DEVNULL
        # communicate input is None
        assert proc.communicate.call_args.kwargs["input"] is None

    def test_subprocess_kwargs_utf8(self) -> None:
        invoker = CliInvoker(cli="claude", timeout_s=5, max_retries=1)
        proc = _mock_popen(stdout="ok\n")
        with patch("tradingagents_cli.llm.invoker.subprocess.Popen", return_value=proc) as popen:
            invoker.run(["claude"], "hi")
        kwargs = popen.call_args.kwargs
        assert kwargs["encoding"] == "utf-8"
        assert kwargs["errors"] == "replace"
        assert kwargs["text"] is True
        assert kwargs["shell"] is False

    def test_pythonioencoding_in_env(self) -> None:
        invoker = CliInvoker(cli="claude", timeout_s=5, max_retries=1)
        proc = _mock_popen(stdout="ok\n")
        with patch("tradingagents_cli.llm.invoker.subprocess.Popen", return_value=proc) as popen:
            invoker.run(["claude"], "hi")
        env = popen.call_args.kwargs["env"]
        assert env.get("PYTHONIOENCODING") == "utf-8"
