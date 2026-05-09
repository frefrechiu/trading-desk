"""Runner pane — live view of a running analysis.

Shows:
- Top: current ticker + status banner
- Live status line: spinner + elapsed + agent count + ETA + last-activity-ago
- Progress bar (12-step)
- Per-agent DataTable updated by ``AgentEvent`` messages
- Chronological RichLog updated by ``RunnerLine`` messages

The live status line ticks once per second via ``set_interval`` so the user
always sees motion even when between-agent silences would otherwise look
like a freeze.
"""

from __future__ import annotations

import time

from textual.app import ComposeResult
from textual.containers import Container, Vertical
from textual.timer import Timer
from textual.widgets import DataTable, ProgressBar, RichLog, Static


# 12 upstream agent slots — pre-populated so the user sees the plan even
# before the first AgentEvent arrives.
AGENT_ORDER = [
    "market_analyst",
    "social_media_analyst",
    "news_analyst",
    "fundamentals_analyst",
    "bull_researcher",
    "bear_researcher",
    "research_manager",
    "trader",
    "aggressive_debator",
    "conservative_debator",
    "neutral_debator",
    "portfolio_manager",
]

TOTAL_AGENTS = len(AGENT_ORDER)


def _status_glyph(status: str) -> str:
    return {
        "ok": "✓",
        "exit_error": "✗",
        "auth_error": "🔒",
        "rate_limited": "⏱",
        "timeout": "⌛",
        "empty": "∅",
    }.get(status, "?")


def format_latency(seconds: float | None) -> str:
    """Friendly latency string: '3.2s' / '18.5s' / '1m04s' / '—'."""
    if seconds is None or seconds <= 0:
        return "—"
    if seconds < 60:
        return f"{seconds:.1f}s"
    m, s = divmod(int(seconds), 60)
    if m < 60:
        return f"{m}m{s:02d}s"
    h, m = divmod(m, 60)
    return f"{h}h{m:02d}m"


def summarize_agent_output(
    status: str | None,
    output_len: int | None = 0,
    *,
    output_excerpt: str | None = None,
    error: str | None = None,
    stderr_tail: str | None = None,
) -> str:
    """Compact one-line summary of an agent's output for the runner UI.

    Maps the JSONL ``status`` enum + optional output excerpt + optional
    error into a friendly label. The excerpt-based detection picks up
    abstention / scaffolding / wrong-ticker patterns even when the
    subprocess itself returned a "success" status.
    """
    # Subprocess-level failures take priority (the agent never produced
    # meaningful output).
    if status == "auth_error":
        return "error: auth failed"
    if status == "rate_limited":
        return "error: rate limited"
    if status == "timeout":
        return "error: timed out"
    if status == "exit_error":
        if stderr_tail:
            short = stderr_tail.strip().splitlines()[-1][:80] if stderr_tail.strip() else ""
            return f"error: {short}" if short else "error: exit nonzero"
        return "error: exit nonzero"
    if status == "empty":
        return "error: empty output"

    # Process-level error (caught at higher level)
    if error:
        short = error.strip().splitlines()[0][:80]
        return f"error: {short}"

    # Subprocess succeeded — analyse the excerpt if available to detect
    # guard-level conditions (abstention / scaffolding).
    if output_excerpt:
        # Lazy import to avoid circular dependency between trading_desk
        # widget code and the guard module.
        try:
            from tradingagents_cli.agents.utils.guard_utils import (
                looks_like_abstention,
                looks_like_scaffolding,
            )
        except Exception:  # pragma: no cover  # defensive
            looks_like_abstention = lambda _t: False  # type: ignore
            looks_like_scaffolding = lambda _t: False  # type: ignore

        if looks_like_abstention(output_excerpt):
            return "abstained"
        if looks_like_scaffolding(output_excerpt):
            return "scaffolding"

    # Otherwise it's a clean output — show "ok" plus a size hint.
    if output_len and output_len > 0:
        if output_len >= 1000:
            return f"ok ({output_len // 1000}.{(output_len // 100) % 10}k chars)"
        return f"ok ({output_len} chars)"
    return "ok"


# Braille spinner — rotates each tick to give the runner visible motion.
_SPINNER_FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"


def _format_secs(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds}s"
    m, s = divmod(seconds, 60)
    if m < 60:
        return f"{m}m{s:02d}s"
    h, m = divmod(m, 60)
    return f"{h}h{m:02d}m"


def _format_eta(seconds: float | None) -> str:
    if seconds is None or seconds <= 0:
        return "—"
    return _format_secs(seconds)


class RunnerPane(Container):
    DEFAULT_CSS = """
    RunnerPane { height: 1fr; padding: 1 2; }
    RunnerPane > Static#runner-banner { text-style: bold; color: $accent; }
    RunnerPane > Static#runner-livestatus {
        color: $text-muted;
        margin: 0 0 1 0;
    }
    RunnerPane > Static#runner-livestatus.idle { color: $text-disabled; }
    RunnerPane > Static#runner-livestatus.stalled { color: $warning; }
    RunnerPane > ProgressBar#runner-progress {
        width: 1fr;
        margin: 0 0 1 0;
    }
    RunnerPane DataTable { height: 14; }
    RunnerPane RichLog { height: 1fr; border: round $primary-darken-1; }
    """

    # If no event arrives within this many seconds, the status line flips
    # from muted to warning color so the user sees something *might* be off.
    # 180s = 3x typical claude call; lower thresholds (e.g. 90s) trigger false
    # positives on every normal agent.
    STALL_WARN_SECONDS = 180

    # ETA needs at least this many measured latencies before the median-based
    # estimate is shown. With only 1-2 samples, "median" is a single point and
    # is misleadingly precise.
    MIN_LATENCIES_FOR_ETA = 3

    def __init__(self, **kw):
        super().__init__(**kw)
        self._started_at: float | None = None
        self._last_activity_at: float | None = None
        self._row_keys: dict[str, str] = {}
        # Per Discover §6: only count completions of KNOWN agents to keep the
        # bar bounded. Unknown agents still appear in the table but do not
        # advance the fixed-12 progress.
        self._completed_agents: set[str] = set()
        # Per-agent latencies (ms), in completion order. Drives the running
        # ETA estimate.
        self._completed_latencies_ms: list[int] = []
        self._spinner_idx: int = 0
        self._tick_timer: Timer | None = None
        self._current_ticker: str | None = None
        # agent_name -> cli_name mapping (claude/codex/gemini). Set by the
        # app via :meth:`set_cli_mapping` before each run so we can paint the
        # CLI column for every row at start, even before any agent completes.
        self._cli_mapping: dict[str, str] = {}

    def set_cli_mapping(self, mapping: dict[str, str]) -> None:
        """Tell the pane which CLI is configured for each agent. Called by
        the app right before launching an analysis so the CLI column shows
        ``claude``/``codex``/``gemini`` from the first frame."""
        self._cli_mapping = dict(mapping or {})

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Static("Runner: idle", id="runner-banner")
            yield Static("", id="runner-livestatus", classes="idle")
            yield ProgressBar(
                total=TOTAL_AGENTS,
                show_percentage=True,
                show_eta=True,
                id="runner-progress",
            )
            yield DataTable(id="agent-table", cursor_type="row", zebra_stripes=True)
            yield RichLog(id="runner-log", highlight=True, markup=False, max_lines=2000)

    def on_mount(self) -> None:
        table = self.query_one("#agent-table", DataTable)
        # Use explicit lowercase string keys so update_cell(row_key, "cli", ...)
        # resolves correctly. (Without explicit keys, add_columns assigns
        # auto-generated UUIDs and string lookups fail with CellDoesNotExist.)
        table.add_column("Agent", key="agent")
        table.add_column("CLI", key="cli")
        table.add_column("Status", key="status")
        table.add_column("Latency", key="latency")
        table.add_column("Output", key="output")
        table.add_column("Model", key="model")
        self._reset_table()

    def _reset_table(self) -> None:
        table = self.query_one("#agent-table", DataTable)
        table.clear()
        self._row_keys.clear()
        for agent in AGENT_ORDER:
            key = agent
            self._row_keys[agent] = key
            # Pre-populate the CLI column from the configured mapping so the
            # user sees ``claude``/``codex``/``gemini`` per row immediately,
            # without waiting for the agent to actually start producing
            # JSONL events 60-100s later.
            cli_name = self._cli_mapping.get(agent, "—")
            table.add_row(agent, cli_name, "pending", "—", "—", "—", key=key)

    # -- message handlers --------------------------------------------------

    def on_analysis_started(self, ticker: str, trade_date: str, pid: int) -> None:
        now = time.monotonic()
        self._started_at = now
        self._last_activity_at = now
        self._current_ticker = ticker
        self._completed_agents.clear()
        self._completed_latencies_ms.clear()
        self.query_one("#runner-banner", Static).update(
            f"Runner: [bold]{ticker}[/bold] @ {trade_date}  (pid={pid})  status: running…"
        )
        progress = self.query_one("#runner-progress", ProgressBar)
        # Reset to 0/12 and clear any previous semantic styling.
        progress.update(total=TOTAL_AGENTS, progress=0)
        progress.remove_class("partial", "failed")
        self.query_one("#runner-log", RichLog).clear()
        self._reset_table()
        # Kick off the heartbeat tick — once per second while the analysis
        # is alive. The tick rotates a spinner glyph and updates the live
        # status line so the user always sees motion.
        self._start_tick()
        self._refresh_live_status()
        # Paint the running indicator on the first agent IMMEDIATELY so the
        # table isn't all-pending for the first second.
        self._mark_next_pending_running()

    def on_runner_line(self, text: str) -> None:
        self.query_one("#runner-log", RichLog).write(text)
        # Even non-AgentEvent stdout counts as activity.
        self._last_activity_at = time.monotonic()

    def on_agent_event(
        self,
        cli: str,
        agent: str | None,
        status: str,
        latency_ms: int,
        output_len: int,
        model: str | None = None,
        *,
        output_excerpt: str | None = None,
        stderr_tail: str | None = None,
    ) -> None:
        table = self.query_one("#agent-table", DataTable)
        progress = self.query_one("#runner-progress", ProgressBar)
        key = self._row_keys.get(agent or "", None)
        glyph = f"{_status_glyph(status)} {status}"
        latency = format_latency(latency_ms / 1000.0 if latency_ms else None)
        # Output column now shows a SUMMARY ("ok" / "abstained" / "scaffolding"
        # / "error: X") instead of a raw byte count. Surfaces guard-level
        # conditions even when the subprocess succeeded.
        out_str = summarize_agent_output(
            status=status,
            output_len=output_len,
            output_excerpt=output_excerpt,
            stderr_tail=stderr_tail,
        )
        # Model column falls back to CLI provider name when no model is set
        # (per spec: "model name if available, or CLI executable/provider
        # name if model name is unavailable").
        model_str = model or cli or "—"
        if key is None:
            # Unknown agent — append a row but do NOT advance the fixed-12 bar.
            new_key = f"agent-{table.row_count}"
            table.add_row(agent or "?", cli, glyph, latency, out_str, model_str, key=new_key)
            return
        table.update_cell(key, "cli", cli)
        table.update_cell(key, "status", glyph)
        table.update_cell(key, "latency", latency)
        table.update_cell(key, "output", out_str)
        table.update_cell(key, "model", model_str)
        # Count THIS known agent toward progress (idempotent — set ignores dups
        # if the same agent emits multiple events, e.g. retries).
        if agent is not None:
            new_completion = agent not in self._completed_agents
            self._completed_agents.add(agent)
            progress.update(progress=min(len(self._completed_agents), TOTAL_AGENTS))
            # Track latency for ETA only on FIRST completion of each agent —
            # retries shouldn't pollute the ETA estimate with their inflated times.
            if new_completion and latency_ms > 0:
                self._completed_latencies_ms.append(latency_ms)
            # Advance the "⠋ running…" indicator to the NEXT pending agent
            # immediately, without waiting up to 1s for the heartbeat tick.
            # The user perceives instant progression rather than a "stuck"
            # row that occasionally jumps.
            if new_completion:
                self._mark_next_pending_running()
        self._last_activity_at = time.monotonic()
        self._refresh_live_status()

    def on_analysis_failed(self, ticker: str, error: str) -> None:
        """Stop heartbeat + render error summary.

        Per code-review fix: without this handler, an `AnalysisFailed` posted
        AFTER `AnalysisStarted` (e.g., a future timeout-mid-run path) would
        leak the heartbeat timer forever. Currently AnalysisFailed only fires
        on the pre-start Popen exception path, but adding the handler closes
        the structural gap.
        """
        elapsed = (time.monotonic() - self._started_at) if self._started_at else 0
        self._started_at = None
        self._stop_tick()
        self.query_one("#runner-banner", Static).update(
            f"Runner: [bold]{ticker}[/bold]  failed after {_format_secs(elapsed)}: {error}"
        )
        live = self.query_one("#runner-livestatus", Static)
        live.remove_class("idle", "stalled")
        live.update(f"failed · {error}")
        progress = self.query_one("#runner-progress", ProgressBar)
        progress.add_class("failed")

    def on_analysis_finished(self, ticker: str, returncode: int) -> None:
        elapsed = (time.monotonic() - self._started_at) if self._started_at else 0
        self._started_at = None
        self._stop_tick()
        rc_label = {0: "OK", 1: "PARTIAL", 2: "FAILED"}.get(returncode, f"rc={returncode}")
        self.query_one("#runner-banner", Static).update(
            f"Runner: [bold]{ticker}[/bold]  finished {rc_label} in {elapsed/60:.1f} min"
        )
        progress = self.query_one("#runner-progress", ProgressBar)
        # Mark semantic state — bar fill itself stays where it stopped, so
        # the user sees how many agents actually got through.
        if returncode == 0:
            # Force-fill if all 12 didn't emit (some agents may have been
            # short-circuited by the conditional logic, e.g., debate skipped).
            progress.update(progress=TOTAL_AGENTS)
        elif returncode == 1:
            progress.add_class("partial")
        else:
            progress.add_class("failed")
        # Render one final static status line (no spinner) summarising the run.
        live = self.query_one("#runner-livestatus", Static)
        live.remove_class("idle", "stalled")
        live.update(
            f"finished {rc_label} · elapsed {_format_secs(elapsed)} · "
            f"{len(self._completed_agents)}/{TOTAL_AGENTS} agents completed"
        )

    # ------------------------------------------------------------------ heartbeat

    def _start_tick(self) -> None:
        if self._tick_timer is None:
            self._tick_timer = self.set_interval(1.0, self._tick)
        live = self.query_one("#runner-livestatus", Static)
        live.remove_class("idle", "stalled")

    def _stop_tick(self) -> None:
        if self._tick_timer is not None:
            self._tick_timer.stop()
            self._tick_timer = None

    def _tick(self) -> None:
        # Rotate spinner each tick so users see motion even when no log lines
        # arrive.
        self._spinner_idx = (self._spinner_idx + 1) % len(_SPINNER_FRAMES)
        self._refresh_live_status()
        # Also paint a "⠋ running…" hint on the first not-completed agent row
        # so the table doesn't sit all-pending for the 60-100s that the first
        # agent's CLI takes before emitting its first JSONL record.
        self._mark_next_pending_running()

    def _refresh_live_status(self) -> None:
        if self._started_at is None:
            return
        live = self.query_one("#runner-livestatus", Static)
        spinner = _SPINNER_FRAMES[self._spinner_idx]
        elapsed = time.monotonic() - self._started_at
        completed = len(self._completed_agents)
        eta = self._estimate_eta_seconds(elapsed, completed)
        last_activity_ago = (
            time.monotonic() - self._last_activity_at
            if self._last_activity_at is not None
            else 0.0
        )
        # Stall warning if no events in a long time.
        if last_activity_ago > self.STALL_WARN_SECONDS:
            live.remove_class("idle")
            live.add_class("stalled")
        else:
            live.remove_class("stalled")
        last_event_str = f"last event {_format_secs(last_activity_ago)} ago"
        line = (
            f"{spinner}  elapsed {_format_secs(elapsed)}  ·  "
            f"agent {completed}/{TOTAL_AGENTS}  ·  "
            f"ETA {_format_eta(eta)}  ·  {last_event_str}"
        )
        live.update(line)

    def _next_pending_agent(self) -> str | None:
        """First agent in AGENT_ORDER that hasn't yet completed."""
        for agent in AGENT_ORDER:
            if agent not in self._completed_agents:
                return agent
        return None

    def _mark_next_pending_running(self) -> None:
        """Update the first not-yet-completed row's Status cell to a rotating
        spinner + 'running…'. Earlier completed rows keep their ✓/status; later
        rows stay 'pending'. This gives the user one always-moving row even
        before the first JSONL record arrives.
        """
        agent = self._next_pending_agent()
        if agent is None:
            return
        try:
            table = self.query_one("#agent-table", DataTable)
        except Exception:  # pragma: no cover  # widget gone / not mounted
            return
        spinner = _SPINNER_FRAMES[self._spinner_idx]
        try:
            table.update_cell(agent, "status", f"{spinner} running…")
        except Exception:  # pragma: no cover  # row may have been re-keyed
            pass

    def _estimate_eta_seconds(self, elapsed_s: float, completed: int) -> float | None:
        """Estimate remaining seconds.

        Pre-first-completion: return None (no signal yet).
        After: avg per-agent wall-clock × remaining agents.
        Use measured per-agent LATENCIES (the time the LLM call itself took)
        when available, falling back to elapsed/completed. Latencies are a
        better proxy because they exclude graph-overhead between agents.
        """
        if completed == 0:
            return None
        remaining = TOTAL_AGENTS - completed
        if remaining <= 0:
            return 0.0
        # Per code-review fix: only use the latency-based estimator after
        # MIN_LATENCIES_FOR_ETA samples — with 1-2 samples the "median" is
        # a single point and is misleadingly precise.
        if len(self._completed_latencies_ms) >= self.MIN_LATENCIES_FOR_ETA:
            # Use median of last 5 to dampen outliers.
            recent = sorted(self._completed_latencies_ms[-5:])
            mid = recent[len(recent) // 2] / 1000.0
            return mid * remaining
        # Fallback: average wall-clock per completed agent.
        return (elapsed_s / completed) * remaining
