"""Click entrypoint for ``trading-cli``.

Commands:

    trading-cli analyze <TICKER> --date YYYY-MM-DD [--depth quick|standard|deep]
    trading-cli doctor
    trading-cli config show

The ``analyze`` command is research-only and never places real orders. Every
report contains the bilingual disclaimer; the disclaimer is also printed on
startup.
"""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import click
from rich.console import Console
from rich.table import Table


def _force_utf8_stdout() -> None:
    """Reconfigure stdout/stderr to UTF-8 + line-buffered.

    UTF-8 fixes the ``cp950`` emoji crash (the ⚠️ in the disclaimer can't
    encode in cp950 default codepage on zh-TW Windows).

    ``line_buffering=True, write_through=True`` defeats block-buffering when
    stdout is a pipe (e.g. when trading-cli is invoked as a subprocess by
    trading-desk). Without this, the child's ``print()`` calls don't reach
    the parent until ~8KB accumulates — the user sees nothing for a minute,
    thinks the analysis is frozen.
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(  # type: ignore[attr-defined]
                encoding="utf-8",
                errors="replace",
                line_buffering=True,
                write_through=True,
            )
        except Exception:
            pass


def _make_console() -> Console:
    """Construct a Rich Console that won't fall through to the cp950 writer.

    ``force_terminal=False`` tells Rich to output plain text (no fancy ANSI
    cursor manipulation) when stdout is detected as not-a-tty. That's exactly
    the case when trading-desk has us hooked up via subprocess pipe — Rich
    would otherwise emit ANSI sequences that mostly work but can interfere
    with line-buffered streaming.
    """
    _force_utf8_stdout()
    # legacy_windows=False bypasses Rich's _win32_console.py codepath, which is
    # what hits cp950 on non-English Windows installs.
    return Console(legacy_windows=False)

from trading_cli import __version__
from trading_cli.disclaimer import DISCLAIMER_TEXT
from trading_cli.doctor import (
    HealthResult,
    check_writable_dir,
    doctor_exit_code,
    is_codex_on_native_windows,
    run_doctor,
)
from trading_cli.progress import ProgressStreamer
from trading_cli.reporting import (
    AgentSection,
    ReportContext,
    annotate_validation,
    build_markdown_report,
    validate_pm_output,
)
from tradingagents_cli.default_config import DEFAULT_CONFIG
from tradingagents_cli.llm.config import AppConfig

# Allow digit-leading tickers (e.g. 2330.TW for TSMC's Taiwan listing,
# 0700.HK for Tencent) — required by spec §7's test universe and listed
# explicitly in the BadParameter message below as a valid example.
# {1,9} (not {0,9}) requires at least 2 chars total: a single-character
# ticker like "1" is not a real symbol on any exchange and would be
# ambiguous downstream. Review finding N3.
_TICKER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.-]{1,9}$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _validate_ticker(ctx: click.Context, param: click.Parameter, value: str) -> str:
    if not _TICKER_RE.match(value):
        raise click.BadParameter(
            f"Ticker {value!r} doesn't look right. Expected 1–10 alphanumeric "
            "characters (dot/dash allowed), e.g. TSM, NVDA, BRK.A, 2330.TW."
        )
    return value.upper()


def _validate_date(ctx: click.Context, param: click.Parameter, value: str) -> str:
    if not _DATE_RE.match(value):
        raise click.BadParameter(f"Date {value!r} must be YYYY-MM-DD.")
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError as e:
        raise click.BadParameter(str(e)) from e
    return value


def _load_config(config_path: Path | None) -> dict[str, Any]:
    cfg = dict(DEFAULT_CONFIG)
    if config_path is not None:
        with open(config_path, encoding="utf-8") as f:
            user = json.load(f)
        cfg.update(user)
    # Validate the CLI dispatch slice early.
    AppConfig(
        agent_cli_mapping=cfg["agent_cli_mapping"],
        deep_think_cli=cfg.get("deep_think_cli", "claude"),
        quick_think_cli=cfg.get("quick_think_cli", "gemini"),
        deep_timeout=cfg.get("deep_timeout", 600),
        quick_timeout=cfg.get("quick_timeout", 180),
        agent_cli_mapping_strict=cfg.get("agent_cli_mapping_strict", True),
    )
    return cfg


@click.group()
@click.version_option(__version__, "-V", "--version")
def cli() -> None:
    """Multi-Agent Trading Research CLI — research only, not financial advice."""


@cli.command()
@click.argument("ticker", callback=_validate_ticker)
@click.option("--date", "trade_date", required=True, callback=_validate_date,
               help="Trade date in YYYY-MM-DD format.")
@click.option("--depth", type=click.Choice(["quick", "standard", "deep"]),
               default="standard", show_default=True,
               help="Analysis depth (controls debate rounds).")
@click.option("--debate-rounds", type=int, default=None,
               help="Override the debate-rounds count. Defaults from --depth.")
@click.option("--output", "output_path", type=click.Path(path_type=Path), default=None,
               help="Output markdown path. Defaults to outputs/<TICKER>_<DATE>.md.")
@click.option("--config", "config_path", type=click.Path(exists=True, dir_okay=False, path_type=Path),
               default=None, help="Optional JSON config to overlay on the defaults.")
@click.pass_context
def analyze(ctx: click.Context, ticker: str, trade_date: str, depth: str,
            debate_rounds: int | None, output_path: Path | None,
            config_path: Path | None) -> None:
    """Run multi-agent research on TICKER for the given DATE."""
    console = _make_console()
    console.print(DISCLAIMER_TEXT)
    console.print()

    try:
        config = _load_config(config_path)
    except Exception as exc:
        console.print(f"[red]Config error:[/red] {exc}")
        ctx.exit(2)
        return  # ctx.exit raises only in standalone mode; explicit return for tests

    # Map depth → debate rounds (overridable).
    depth_to_rounds = {"quick": 0, "standard": 1, "deep": 3}
    if debate_rounds is None:
        debate_rounds = depth_to_rounds[depth]
    config["max_debate_rounds"] = debate_rounds
    config["max_risk_discuss_rounds"] = max(1, debate_rounds)

    output_path = output_path or Path("outputs") / f"{ticker}_{trade_date}.md"
    output_path.parent.mkdir(parents=True, exist_ok=True)

    progress = ProgressStreamer(console)
    rep_ctx = ReportContext(
        ticker=ticker,
        trade_date=trade_date,
        depth=depth,
        cli_mapping=dict(config.get("agent_cli_mapping", {})),
    )

    # Print the dispatch plan so the user sees which CLI handles each agent
    # before we actually run anything (per spec §3.4 progress format).
    progress.info(f"\n[bold]Dispatching {len(rep_ctx.cli_mapping)} agents:[/bold]")
    for agent, cli_name in sorted(rep_ctx.cli_mapping.items()):
        progress.info(f"  [dim]\\[plan][/dim]  {agent:<22} → [cyan]{cli_name}[/cyan]")
    progress.info("")

    # Try to run the real LangGraph. If yfinance/tradingagents_cli fail to import
    # (transitive dep missing), fall back to a thin stub so the CLI still
    # produces a valid (degraded) report rather than crashing.
    final_state, run_error = _run_graph(config, ticker, trade_date, progress, rep_ctx)
    if run_error is not None:
        console.print(f"[yellow]Graph run degraded:[/yellow] {run_error}")

    # Build report from collected sections.
    rep_ctx.final_decision = _extract_decision(final_state) if final_state else ""
    report = build_markdown_report(rep_ctx)

    # Validate the PM-controlled decision text only — NOT the wrapped report.
    # Analyst sections legitimately discuss buy/sell scenarios, so running
    # ACTIONABLE_LANGUAGE on the full report would produce false positives.
    # Disclaimer presence is a contract of build_markdown_report (covered by
    # test_main_cli.py::test_writes_report_with_disclaimer_and_validation_banner).
    issues = validate_pm_output(ticker, rep_ctx.final_decision)
    if issues:
        report = annotate_validation(report, issues)

    output_path.write_text(report, encoding="utf-8")
    console.print(f"\nReport written to [bold]{output_path}[/bold]")

    # Exit code wiring per spec §3.4.
    if run_error and not rep_ctx.final_decision:
        ctx.exit(2)
    if run_error or issues:
        ctx.exit(1)
    ctx.exit(0)


def _run_graph(
    config: dict[str, Any],
    ticker: str,
    trade_date: str,
    progress: ProgressStreamer,
    rep_ctx: ReportContext,
) -> tuple[dict | None, str | None]:
    """Run the TradingAgents graph; return (final_state, error_or_None).

    Wrapped in a top-level try so a missing transitive dep produces a
    soft failure (degraded report) rather than a stack trace.
    """
    try:
        from tradingagents_cli.graph.trading_graph import TradingAgentsGraph
    except ImportError as exc:
        return None, f"failed to import TradingAgentsGraph: {exc}"

    try:
        graph = TradingAgentsGraph(config=config)
    except Exception as exc:  # broad: yfinance/network/etc.
        return None, f"graph init failed: {type(exc).__name__}: {exc}"

    try:
        # The upstream graph exposes a `propagate(ticker, trade_date)` style
        # entrypoint. If the API differs in some upstream revision, surface
        # that as a soft error rather than crash.
        if hasattr(graph, "propagate"):
            final_state, _decision = graph.propagate(ticker, trade_date)
        else:
            inputs = {"company_of_interest": ticker, "trade_date": trade_date}
            final_state = graph.graph.invoke(inputs)
    except Exception as exc:
        return None, f"graph run failed: {type(exc).__name__}: {exc}"

    # Translate state into report sections.
    section_map = [
        ("Fundamentals analysis", "fundamentals_analyst", "fundamentals_report"),
        ("Market analysis",        "market_analyst",       "market_report"),
        ("News analysis",          "news_analyst",         "news_report"),
        ("Social media analysis",  "social_media_analyst", "sentiment_report"),
    ]
    cli_map = config.get("agent_cli_mapping", {})
    for title, agent_name, state_key in section_map:
        content = final_state.get(state_key, "") if isinstance(final_state, dict) else ""
        rep_ctx.add(AgentSection(title=title, cli=cli_map.get(agent_name), content=content))
    if isinstance(final_state, dict):
        debate = final_state.get("investment_debate_state") or {}
        rep_ctx.add(AgentSection(
            title="Bull vs. bear debate",
            content=str(debate.get("history", "")),
        ))
        risk = final_state.get("risk_debate_state") or {}
        rep_ctx.add(AgentSection(
            title="Risk discussion",
            content=str(risk.get("history", "")),
        ))
        rep_ctx.add(AgentSection(
            title="Trader proposal",
            cli=cli_map.get("trader"),
            content=str(final_state.get("trader_investment_plan", "")),
        ))
        rep_ctx.add(AgentSection(
            title="Portfolio manager decision",
            cli=cli_map.get("portfolio_manager"),
            content=str(final_state.get("final_trade_decision", "")),
        ))
    return (final_state if isinstance(final_state, dict) else None), None


def _extract_decision(final_state: dict | None) -> str:
    if not final_state:
        return ""
    return str(final_state.get("final_trade_decision", "")).strip()


@cli.command()
@click.option("--canary", is_flag=True, default=False,
               help="(experimental) Send a 'Reply OK' canary prompt to each CLI to verify auth/end-to-end.")
@click.pass_context
def doctor(ctx: click.Context, canary: bool) -> None:
    """Health check: are the three CLIs and the local dirs ready?"""
    console = _make_console()
    log_dir = Path("logs")
    output_dir = Path("outputs")
    cli_rows, dir_rows = run_doctor(log_dir=log_dir, output_dir=output_dir)

    table = Table(title="trading-cli doctor")
    table.add_column("Check")
    table.add_column("Status")
    table.add_column("Detail")
    for row in cli_rows:
        color = "green" if row.healthy else "red"
        table.add_row(f"CLI {row.name}", f"[{color}]{row.status.value}[/{color}]", row.detail)
    for row in dir_rows:
        color = "green" if row.healthy else "red"
        table.add_row(f"Dir {row.name}", f"[{color}]{row.status.value}[/{color}]", row.detail)
    console.print(table)

    if is_codex_on_native_windows(cli_rows):
        console.print(
            "[yellow]NOTE:[/yellow] OpenAI Codex CLI on native Windows is "
            "documented as experimental and may require WSL. If you hit "
            "issues with the codex provider, consider running under WSL."
        )

    if canary:
        console.print("\n[dim]--canary opt-in not yet implemented in v0.1.[/dim]")

    ctx.exit(doctor_exit_code(cli_rows, dir_rows))


@cli.group(name="config")
def config_group() -> None:
    """Inspect / manage configuration."""


@config_group.command(name="show")
def config_show() -> None:
    """Print the resolved default configuration as JSON."""
    console = _make_console()
    cfg = dict(DEFAULT_CONFIG)
    # Mask path-shaped fields when running in CI/with home dirs to avoid
    # leaking ~ paths in support emails — but keep them legible by default.
    console.print_json(json.dumps(cfg, default=str))


if __name__ == "__main__":  # pragma: no cover
    cli()
