"""Health check for the three CLIs and the local file system.

INTENTIONAL SPEC DEVIATION (§3.4): The spec says "respond to --version (or the
closest equivalent)". We use ``--help`` instead. Reasoning (from the debate
gate):

- ``claude --version`` checks for updates over the network and may hang
  on offline / corporate-proxy machines.
- ``codex --version`` historically prompts for API key setup if no env var
  is set, which hangs stdin.
- ``gemini --version`` may open a browser for OAuth in expired-token state.

``--help`` is offline, fast, and deterministic on all three CLIs at the time
of this writing. Some CLIs return exit code 1 from ``--help`` (correct
behaviour), so we accept either ``0`` or ``1``. Per Define §A7.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Iterable

from tradingagents_cli.llm.invoker import RUN_KWARGS_BASE, _windows_creationflags


class HealthResult(str, Enum):
    OK = "ok"
    NOT_FOUND = "not_found"
    TIMEOUT = "timeout"
    ERROR = "error"


@dataclass
class CheckRow:
    name: str
    status: HealthResult
    detail: str = ""

    @property
    def healthy(self) -> bool:
        return self.status == HealthResult.OK


def health_check(cli_name: str, timeout_s: float = 5.0) -> CheckRow:
    """Probe ``<cli_name> --help`` for liveness."""
    binary = shutil.which(cli_name)
    if binary is None:
        return CheckRow(cli_name, HealthResult.NOT_FOUND,
                         f"not on PATH (looked for {cli_name!r})")
    try:
        result = subprocess.run(
            [binary, "--help"],
            timeout=timeout_s,
            **{**RUN_KWARGS_BASE, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL},  # type: ignore[arg-type]
            creationflags=_windows_creationflags(),
        )
        if result.returncode in (0, 1):
            return CheckRow(cli_name, HealthResult.OK, binary)
        return CheckRow(cli_name, HealthResult.ERROR,
                         f"exit {result.returncode} from {binary}")
    except subprocess.TimeoutExpired:
        return CheckRow(cli_name, HealthResult.TIMEOUT,
                         f"timed out after {timeout_s}s")
    except Exception as exc:  # pragma: no cover  # defensive
        return CheckRow(cli_name, HealthResult.ERROR, str(exc))


def check_writable_dir(path: Path) -> CheckRow:
    """Check a directory is writable; create if missing."""
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".write-probe"
        probe.write_text("x", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        return CheckRow(str(path), HealthResult.ERROR, str(exc))
    return CheckRow(str(path), HealthResult.OK, "writable")


def run_doctor(
    cli_names: Iterable[str] = ("claude", "codex", "gemini"),
    *,
    log_dir: Path | None = None,
    output_dir: Path | None = None,
    timeout_s: float = 5.0,
) -> tuple[list[CheckRow], list[CheckRow]]:
    """Run all health checks. Returns (cli_rows, dir_rows)."""
    cli_rows = [health_check(name, timeout_s=timeout_s) for name in cli_names]
    dir_rows = []
    if log_dir is not None:
        dir_rows.append(check_writable_dir(log_dir))
    if output_dir is not None:
        dir_rows.append(check_writable_dir(output_dir))
    return cli_rows, dir_rows


CANARY_PROMPT = "Reply with the single word OK."
CANARY_TIMEOUT_S = 60.0


def canary_check(cli_name: str, timeout_s: float = CANARY_TIMEOUT_S) -> CheckRow:
    """End-to-end provider probe: one tiny prompt through the real CLI.

    Unlike :func:`health_check` (``--help`` liveness only), this verifies
    auth/eligibility by actually invoking the model once. ``max_retries=1``:
    a canary must never burn retry backoff time.
    """
    from tradingagents_cli.llm.cli_llm import _CLI_CLASSES
    from tradingagents_cli.llm.invoker import CliError, CliInvoker

    cls = _CLI_CLASSES.get(cli_name)
    if cls is None:
        return CheckRow(cli_name, HealthResult.ERROR, f"unknown CLI {cli_name!r}")
    wrapper = cls(timeout=int(timeout_s))
    try:
        args = wrapper._build_args(CANARY_PROMPT)
    except RuntimeError as exc:  # executable not on PATH
        return CheckRow(cli_name, HealthResult.NOT_FOUND, str(exc))
    invoker = CliInvoker(
        cli=cli_name,
        timeout_s=int(timeout_s),
        max_retries=1,
        agent_label="canary",
    )
    try:
        output = invoker.run(args, CANARY_PROMPT)
    except CliError as exc:
        return CheckRow(cli_name, HealthResult.ERROR, str(exc))
    return CheckRow(cli_name, HealthResult.OK, f"responded ({len(output)} chars)")


def run_canary(
    cli_names: Iterable[str], timeout_s: float = CANARY_TIMEOUT_S
) -> list[CheckRow]:
    """Canary each distinct provider once (sorted for stable output)."""
    return [canary_check(name, timeout_s=timeout_s) for name in sorted(set(cli_names))]


def pdf_backend_checks() -> list[CheckRow]:
    """Report availability of the *optional* PDF backends.

    These rows are informational: a missing PDF backend never fails doctor
    (PDF export is an optional feature; md/html/json work without it).
    """
    from trading_cli.exporters.pdf import find_chromium, weasyprint_available

    rows = []
    version = weasyprint_available()
    rows.append(CheckRow(
        "weasyprint",
        HealthResult.OK if version else HealthResult.NOT_FOUND,
        version or "optional — pip install 'trading-cli[pdf]'",
    ))
    exe = find_chromium()
    rows.append(CheckRow(
        "chromium",
        HealthResult.OK if exe else HealthResult.NOT_FOUND,
        exe or "optional — install Chrome/Edge for --formats pdf",
    ))
    return rows


def doctor_exit_code(cli_rows: list[CheckRow], dir_rows: list[CheckRow]) -> int:
    """0 if everything OK, 1 otherwise."""
    if all(r.healthy for r in cli_rows) and all(r.healthy for r in dir_rows):
        return 0
    return 1


def is_codex_on_native_windows(cli_rows: list[CheckRow]) -> bool:
    """Heuristic: are we running native Windows AND was codex selected?

    OpenAI's Codex CLI docs flag Windows support as experimental and may
    require WSL — surface a warning if so.
    """
    if sys.platform != "win32":
        return False
    return any(r.name == "codex" and r.healthy for r in cli_rows)
