"""Subprocess invocation, retry, sanitization, and circuit-breaker for CLI LLM wrappers.

This is the foundation layer. Every CLI subprocess call in the codebase goes through
:class:`CliInvoker.run` so Windows-specific kwargs, retry policy, output sanitization,
and structured logging are applied uniformly.
"""

from __future__ import annotations

import os
import random
import re
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from tradingagents_cli.llm.logger import JsonlLogger

# ---------------------------------------------------------------------------
# Error taxonomy
# ---------------------------------------------------------------------------


class CliError(RuntimeError):
    """Base for all CLI-wrapper errors.

    ``cli`` / ``agent`` carry structured context for failure reporting
    (populated by :class:`CliInvoker` where known).
    """

    cli: str | None = None
    agent: str | None = None


class CliAuthError(CliError):
    """Authentication failure — must NOT be retried."""


class CliIneligibleError(CliError):
    """Account/plan ineligibility or CLI misconfiguration — must NOT be retried.

    Example: gemini's "please migrate to the Antigravity suite" eligibility
    error. Retrying cannot succeed; the user has to act.
    """


class CliNotFoundError(CliError):
    """CLI executable missing or unlaunchable — must NOT be retried."""


class CliRateLimitError(CliError):
    """Rate limit hit — retry with backoff + jitter."""


class CliTimeoutError(CliError):
    """Subprocess wall-clock timeout."""


class CliEmptyOutputError(CliError):
    """Process exited 0 but produced no usable stdout."""


class CliExitError(CliError):
    """Non-zero exit, none of the more specific classes apply."""


class CliUnavailableError(CliError):
    """Circuit is open for this CLI; fail fast."""


#: Errors where a retry cannot change the outcome: fail after one attempt.
NON_RETRYABLE_ERRORS = (CliAuthError, CliIneligibleError, CliNotFoundError)


# ---------------------------------------------------------------------------
# Output sanitization
# ---------------------------------------------------------------------------

# OSC sequence: ESC ] params ST, where ST is BEL (\x07) or ESC \ (\x1b\\).
# Must run BEFORE ANSI_RE so the ESC ] introducer + parameters + terminator
# are consumed as a single unit (full strip for the well-formed case).
# Review finding I2.
OSC_RE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
# CSI/Fe ANSI escapes. The single-byte branch INCLUDES ']' (0x5D) on
# purpose: when an OSC sequence is truncated mid-stream (e.g. subprocess
# killed before emitting BEL/ST), OSC_RE won't match. ANSI_RE then at
# least consumes the bare `\x1b]` introducer so the ESC control byte
# never reaches the LLM output. Params (e.g. `0;title`) may leak as
# best-effort plain text — better than passing through a raw control byte.
# Review finding N2 (orchestrator follow-up to I2).
ANSI_RE = re.compile(r"\x1b(?:[@-Z\\-_]|\[[0-9;?]*[ -/]*[@-~])")
# Reasoning-leak <think>...</think> blocks. DOTALL so `.` matches newlines.
THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)
# UTF-8 BOM (﻿) — Windows CLIs occasionally prepend.
BOM = "﻿"
# Common Unicode spinner characters that can prefix output before a newline.
SPINNER_RE = re.compile(r"^[⠀-⣿]+\s*", re.MULTILINE)


def sanitize_output(text: str) -> str:
    """Strip BOM, ``<think>`` blocks, ANSI escapes, and surrounding whitespace.

    The order matters: BOM first so subsequent regexes anchor correctly,
    THINK blocks before ANSI (CSI inside <think> stays inside the block),
    OSC before ANSI (so the OSC introducer is consumed as part of the
    full OSC sequence rather than as a bare Fe escape).
    """
    if not text:
        return ""
    text = text.lstrip(BOM)
    text = THINK_RE.sub("", text)
    text = OSC_RE.sub("", text)
    text = ANSI_RE.sub("", text)
    text = SPINNER_RE.sub("", text)
    return text.strip()


# ---------------------------------------------------------------------------
# Circuit breaker
# ---------------------------------------------------------------------------


@dataclass
class CircuitBreaker:
    """Per-CLI failure tracker that opens after N consecutive failures.

    Half-open behaviour: when ``recovery_seconds`` have elapsed since the
    breaker opened, the next call is allowed through and resets the counter
    on success (or re-opens on failure).
    """

    failure_threshold: int = 3
    recovery_seconds: int = 120
    _failures: dict[str, int] = field(default_factory=dict)
    _opened_at: dict[str, float] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def check(self, cli: str) -> None:
        with self._lock:
            opened = self._opened_at.get(cli)
            if opened is None:
                return
            elapsed = time.monotonic() - opened
            if elapsed >= self.recovery_seconds:
                # half-open: clear and allow one attempt
                self._opened_at.pop(cli, None)
                self._failures[cli] = 0
                return
            remaining = int(self.recovery_seconds - elapsed)
            raise CliUnavailableError(
                f"{cli} circuit open ({self.failure_threshold} consecutive failures); "
                f"retry after ~{remaining}s"
            )

    def record_success(self, cli: str) -> None:
        with self._lock:
            self._failures[cli] = 0

    def record_failure(self, cli: str) -> None:
        with self._lock:
            self._failures[cli] = self._failures.get(cli, 0) + 1
            if self._failures[cli] >= self.failure_threshold:
                self._opened_at[cli] = time.monotonic()

    def is_open(self, cli: str) -> bool:
        with self._lock:
            opened = self._opened_at.get(cli)
            if opened is None:
                return False
            return (time.monotonic() - opened) < self.recovery_seconds


# ---------------------------------------------------------------------------
# Subprocess foundation
# ---------------------------------------------------------------------------

RUN_KWARGS_BASE: dict[str, object] = {
    "stdout": subprocess.PIPE,
    "stderr": subprocess.PIPE,
    "encoding": "utf-8",
    "errors": "replace",
    "text": True,
    "shell": False,
}


def _windows_creationflags() -> int:
    """Windows-only flags: suppress visible window, allow CTRL_BREAK cleanup."""
    if sys.platform != "win32":
        return 0
    flags = 0
    flags |= getattr(subprocess, "CREATE_NO_WINDOW", 0)
    flags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    return flags


_AUTH_KEYWORDS = (
    "unauthorized",
    "401",
    "403",
    "credential",
    "token expired",
    "please login",
    "please log in",
    "not authenticated",
)
# Generic "auth" word check is risky (false positives on "authoritative"),
# so use bounded markers. Add them above as needed.
_RATE_KEYWORDS = ("rate limit", "429", "quota exceeded", "too many requests")
# Account-eligibility / plan-migration / CLI-misconfiguration markers.
# These are permanent for the current account+config: retrying cannot help.
# "migrate to" covers gemini's "please migrate to the Antigravity suite of
# products" eligibility shutdown (the observed MU-run failure).
_INELIGIBLE_KEYWORDS = (
    "ineligible",
    "not eligible",
    "eligibility",
    "migrate to",
    "antigravity",
    "no longer supported",
    "no longer available",
    "unknown option",
    "unrecognized option",
    "unknown argument",
    "unknown command",
)


def _classify_stderr(stderr: str) -> type[CliError]:
    """Pick the right error class based on stderr keywords."""
    low = (stderr or "").lower()
    if any(k in low for k in _AUTH_KEYWORDS):
        return CliAuthError
    if any(k in low for k in _RATE_KEYWORDS):
        return CliRateLimitError
    if any(k in low for k in _INELIGIBLE_KEYWORDS):
        return CliIneligibleError
    return CliExitError


# Redact anything that looks like a credential before an error message can
# reach reports, manifests, or logs. Keeps the message concise AND safe.
_SECRET_RE = re.compile(
    r"(?i)\b((?:api[_-]?key|access[_-]?token|refresh[_-]?token|authorization|"
    r"bearer|password|secret|client[_-]?secret)\b[=:\s\"']*)[A-Za-z0-9_\-./+]{6,}"
)


def redact_secrets(text: str) -> str:
    """Mask credential-looking values in provider error text."""
    if not text:
        return ""
    return _SECRET_RE.sub(r"\1[REDACTED]", text)


def _short(text: str, n: int = 500) -> str:
    if not text:
        return ""
    text = redact_secrets(text.strip())
    return text if len(text) <= n else "…" + text[-n:]


# ---------------------------------------------------------------------------
# CliInvoker
# ---------------------------------------------------------------------------


@dataclass
class CliInvoker:
    """Run a CLI subprocess with retry, sanitization, logging, and circuit breaking.

    Construct one per `(cli, agent)` pair so the agent label is preserved in logs.
    All instances may share the same ``breaker`` and ``logger``.
    """

    cli: str
    timeout_s: int
    max_retries: int = 3
    backoff_seq: tuple[int, ...] = (2, 8, 30)
    stdin_threshold: int = 7000
    sleep_fn: Callable[[float], None] = time.sleep
    rng: Callable[[], float] = random.random
    breaker: CircuitBreaker | None = None
    logger: JsonlLogger | None = None
    agent_label: str | None = None
    model: str | None = None

    def run(self, args: list[str], prompt: str) -> str:
        """Execute the CLI, returning sanitized stdout. Raises a ``CliError`` subclass on failure."""
        if self.breaker is not None:
            self.breaker.check(self.cli)

        last_exc: BaseException | None = None
        for attempt in range(self.max_retries):
            try:
                output = self._invoke_once(args, prompt)
                if self.breaker is not None:
                    self.breaker.record_success(self.cli)
                return output
            except NON_RETRYABLE_ERRORS:
                # Auth / eligibility / config / missing-executable: retrying
                # cannot change the outcome. Trip breaker immediately.
                if self.breaker is not None:
                    self.breaker.record_failure(self.cli)
                raise
            except (CliRateLimitError, CliTimeoutError, CliExitError, CliEmptyOutputError) as exc:
                last_exc = exc
                if attempt + 1 == self.max_retries:
                    if self.breaker is not None:
                        self.breaker.record_failure(self.cli)
                    raise
                # Backoff with 15% jitter to avoid thundering herd.
                base = self.backoff_seq[min(attempt, len(self.backoff_seq) - 1)]
                jitter = base * (0.85 + self.rng() * 0.30)
                self.sleep_fn(jitter)

        # Defensive — loop above should always return or raise.
        assert last_exc is not None
        raise last_exc  # pragma: no cover

    # -- internals ----------------------------------------------------------

    def _invoke_once(self, args: list[str], prompt: str) -> str:
        use_stdin = len(prompt) >= self.stdin_threshold
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}

        try:
            proc = subprocess.Popen(
                args,
                stdin=subprocess.PIPE if use_stdin else subprocess.DEVNULL,
                **RUN_KWARGS_BASE,  # type: ignore[arg-type]
                creationflags=_windows_creationflags(),
                env=env,
            )
        except OSError as exc:
            # Missing/unlaunchable executable — non-retryable.
            self._log("not_found", prompt, "", 0, str(exc))
            raise self._error(
                CliNotFoundError, f"{self.cli} could not be launched: {exc}"
            ) from exc

        start = time.monotonic()
        stdout: str = ""
        stderr: str = ""
        try:
            stdout, stderr = proc.communicate(
                input=prompt if use_stdin else None,
                timeout=self.timeout_s,
            )
        except subprocess.TimeoutExpired:
            self._kill(proc)
            latency_ms = int((time.monotonic() - start) * 1000)
            self._log("timeout", prompt, "", latency_ms, "")
            raise self._error(
                CliTimeoutError, f"{self.cli} timed out after {self.timeout_s}s"
            ) from None

        latency_ms = int((time.monotonic() - start) * 1000)
        sanitized = sanitize_output(stdout or "")

        if proc.returncode != 0:
            err_cls = _classify_stderr(stderr)
            status = {
                CliAuthError: "auth_error",
                CliRateLimitError: "rate_limited",
                CliIneligibleError: "ineligible",
                CliExitError: "exit_error",
            }[err_cls]
            self._log(status, prompt, sanitized, latency_ms, stderr)
            raise self._error(
                err_cls, f"{self.cli} exit {proc.returncode}: {_short(stderr)}"
            )

        if not sanitized:
            self._log("empty", prompt, sanitized, latency_ms, stderr)
            raise self._error(
                CliEmptyOutputError, f"{self.cli} returned empty output"
            )

        self._log("ok", prompt, sanitized, latency_ms, stderr)
        return sanitized

    def _error(self, err_cls: type[CliError], message: str) -> CliError:
        """Build a CliError carrying provider/agent context for reporting."""
        err = err_cls(message)
        err.cli = self.cli
        err.agent = self.agent_label
        return err

    def _kill(self, proc: subprocess.Popen) -> None:
        try:
            if sys.platform == "win32":
                # CTRL_BREAK_EVENT requires the process group flag we set above.
                proc.send_signal(getattr(signal, "CTRL_BREAK_EVENT"))
            else:
                proc.terminate()
            proc.wait(timeout=5)
        except Exception:  # pragma: no cover - best-effort cleanup
            try:
                proc.kill()
            except Exception:
                pass
        finally:
            try:
                proc.communicate(timeout=2)
            except Exception:  # pragma: no cover
                pass

    def _log(
        self,
        status: str,
        prompt: str,
        output: str,
        latency_ms: int,
        stderr: str,
    ) -> None:
        if self.logger is None:
            return
        # Include a short excerpt of the output so the trading-desk runner
        # can run guard heuristics (looks_like_abstention / scaffolding) and
        # show "abstained" / "scaffolding" in the Output column instead of
        # just byte counts. 500 chars is enough for most patterns
        # (scaffolding phrases tend to appear at start of degraded outputs).
        output_excerpt = (output or "")[:500] if output else ""
        self.logger.write(
            cli=self.cli,
            agent=self.agent_label,
            output_excerpt=output_excerpt,
            model=self.model,
            prompt=prompt,
            output_len=len(output or ""),
            latency_ms=latency_ms,
            status=status,
            stderr_tail=_short(stderr) if stderr else None,
        )
