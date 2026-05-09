"""Rich-based progress streaming for ``trading-cli analyze``.

Stdout format (per spec §3.4):

    [09:14:02]  fundamentals_analyst  → claude   running...
    [09:14:48]  fundamentals_analyst  → claude   done (46s, 2.1k chars out)
"""

from __future__ import annotations

import time
from contextlib import contextmanager
from datetime import datetime
from typing import Iterator

from rich.console import Console


class ProgressStreamer:
    """Lightweight per-agent progress logger to stdout.

    Use as a context manager around each agent invocation:

        with progress.agent("fundamentals_analyst", "claude") as event:
            output = run_agent(...)
            event.set_output_len(len(output))
    """

    def __init__(self, console: Console | None = None) -> None:
        self._console = console or Console()

    @contextmanager
    def agent(self, agent_label: str, cli: str) -> Iterator["AgentEvent"]:
        ts = datetime.now().strftime("%H:%M:%S")
        self._console.print(
            f"[dim]\\[{ts}][/dim]  [bold]{agent_label:<22}[/bold] "
            f"→ [cyan]{cli:<7}[/cyan] running..."
        )
        event = AgentEvent(agent_label=agent_label, cli=cli, started_at=time.monotonic())
        try:
            yield event
        except Exception as exc:
            elapsed = time.monotonic() - event.started_at
            ts2 = datetime.now().strftime("%H:%M:%S")
            self._console.print(
                f"[dim]\\[{ts2}][/dim]  [bold]{agent_label:<22}[/bold] "
                f"→ [cyan]{cli:<7}[/cyan] [red]FAILED[/red] "
                f"({elapsed:.0f}s, {type(exc).__name__})"
            )
            raise
        else:
            elapsed = time.monotonic() - event.started_at
            ts2 = datetime.now().strftime("%H:%M:%S")
            length_part = f"{event.output_len // 1000}.{(event.output_len // 100) % 10}k chars" \
                if event.output_len >= 1000 else f"{event.output_len} chars"
            self._console.print(
                f"[dim]\\[{ts2}][/dim]  [bold]{agent_label:<22}[/bold] "
                f"→ [cyan]{cli:<7}[/cyan] [green]done[/green] "
                f"({elapsed:.0f}s, {length_part} out)"
            )

    def info(self, msg: str) -> None:
        self._console.print(msg)


class AgentEvent:
    def __init__(self, *, agent_label: str, cli: str, started_at: float) -> None:
        self.agent_label = agent_label
        self.cli = cli
        self.started_at = started_at
        self.output_len = 0

    def set_output_len(self, n: int) -> None:
        self.output_len = n
