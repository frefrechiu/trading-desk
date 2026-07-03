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
from dataclasses import dataclass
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
    pdf_backend_checks,
    run_canary,
    run_doctor,
)
from trading_cli.exporters import (
    DEFAULT_FORMATS,
    allocate_run_id,
    export_run,
    parse_formats,
)
from trading_cli.exporters.fsio import atomic_write_text
from trading_cli.exporters.models import (
    AgentResult,
    Decision,
    ExportState,
    ReportArtifacts,
    RunManifest,
    RunResult,
    RunStatus,
    SourceRef,
    extract_rating,
)
from trading_cli.exporters.pdf import PDF_BACKENDS
from trading_cli.exporters.tearsheet import build_tearsheet_rows, strip_contract_lines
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

_FALLBACK_CLIS = ("claude", "codex", "gemini")


@dataclass
class RunError:
    """Structured graph/provider failure — str() keeps legacy message shape."""

    message: str
    cli: str | None = None
    agent_label: str | None = None
    kind: str = "error"  # preflight | provider_error | import_error | init_error | graph_error

    def __str__(self) -> str:
        return self.message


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


def _load_config(config_path: Path | None, use_user_config: bool = True) -> dict[str, Any]:
    cfg = dict(DEFAULT_CONFIG)
    if use_user_config:
        from trading_cli.setup.store import load_user_config

        user_cfg = load_user_config()
        if user_cfg:
            cfg.update(user_cfg)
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


def _is_interactive() -> bool:
    """Both streams are TTYs — safe to prompt (never true under CliRunner/CI)."""
    return sys.stdin.isatty() and sys.stdout.isatty()


@click.group()
@click.version_option(__version__, "-V", "--version")
def cli() -> None:
    """Multi-Agent Trading Research CLI — research only, not financial advice."""
    # Fill os.environ gaps from the wizard-written credentials file. Real
    # environment variables always win (load_env_file is setdefault-only).
    from trading_cli.setup.store import load_env_file

    load_env_file()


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
               help="Legacy markdown output path. Without --formats this writes ONLY "
                    "the markdown report to the given path (pre-multi-format behaviour); "
                    "with --formats, the markdown goes here and other artifacts go to "
                    "the outputs dir.")
@click.option("--config", "config_path", type=click.Path(exists=True, dir_okay=False, path_type=Path),
               default=None, help="Optional JSON config to overlay on the defaults.")
@click.option("--formats", "formats_spec", default=None, metavar="LIST",
               help="Comma-separated artifact formats: md,html,pdf,json. "
                    f"Default: {','.join(DEFAULT_FORMATS)}.")
@click.option("--reports-dir", "reports_dir", default=None,
               type=click.Path(path_type=Path, file_okay=False),
               help="Directory for markdown reports. Default: reports/")
@click.option("--outputs-dir", "outputs_dir_opt", default=None,
               type=click.Path(path_type=Path, file_okay=False),
               help="Directory for per-run artifact folders. Default: outputs/")
@click.option("--pdf-backend", "pdf_backend", type=click.Choice(list(PDF_BACKENDS)),
               default="auto", show_default=True,
               help="PDF renderer: weasyprint (pip extra), chromium (local Chrome/Edge), "
                    "or auto (try both).")
@click.option("--fallback-cli", "fallback_cli", type=click.Choice(list(_FALLBACK_CLIS)),
               default=None,
               help="Explicit fallback provider: when a configured provider fails the "
                    "preflight canary, its agents are LOUDLY remapped to this CLI. "
                    "Without this option the first healthy CLI (claude, codex, gemini "
                    "order) is auto-selected; --strict-providers aborts instead.")
@click.option("--preflight/--no-preflight", "preflight", default=True, show_default=True,
               help="Send a tiny canary prompt to each configured provider before the "
                    "(expensive) graph run to catch auth/eligibility failures early.")
@click.option("--strict-providers", "strict_providers", is_flag=True, default=False,
               show_default=True,
               help="Fail fast when a configured provider fails the preflight "
                    "canary, instead of auto-remapping its agents to a healthy CLI.")
@click.option("--no-user-config", "no_user_config", is_flag=True, default=False,
               help="Ignore the saved user config ($TRADINGAGENTS_HOME/config.json); "
                    "use built-in defaults plus --config only.")
@click.pass_context
def analyze(ctx: click.Context, ticker: str, trade_date: str, depth: str,
            debate_rounds: int | None, output_path: Path | None,
            config_path: Path | None, formats_spec: str | None,
            reports_dir: Path | None, outputs_dir_opt: Path | None,
            pdf_backend: str, fallback_cli: str | None, preflight: bool,
            strict_providers: bool, no_user_config: bool) -> None:
    """Run multi-agent research on TICKER for the given DATE."""
    console = _make_console()
    console.print(DISCLAIMER_TEXT)
    console.print()
    started_at = datetime.now(timezone.utc)

    # Legacy contract: `--output PATH` alone reproduces the pre-multi-format
    # behaviour exactly (one markdown file at PATH, nothing else). Adding
    # --formats opts into the artifact pipeline alongside the custom md path.
    legacy_only = output_path is not None and formats_spec is None
    try:
        formats = parse_formats(formats_spec) if formats_spec else set(DEFAULT_FORMATS)
    except ValueError as exc:
        raise click.BadParameter(str(exc), param_hint="--formats") from exc
    if output_path is not None:
        # Naming a markdown destination implies wanting the markdown, even if
        # --formats omitted "md" — otherwise PATH would silently stay empty.
        formats.add("md")

    # First-run offer (spec §6.7): interactive terminal, nothing saved yet.
    from trading_cli.setup.store import user_config_path

    if (config_path is None and not no_user_config
            and not user_config_path().exists() and _is_interactive()):
        if click.confirm("No saved setup found — run setup now?", default=True):
            from trading_cli.setup.wizard import run_wizard

            if run_wizard(console) != 0:
                ctx.exit(1)

    try:
        config = _load_config(config_path, use_user_config=not no_user_config)
    except Exception as exc:
        console.print(f"[red]Config error:[/red] {exc}")
        ctx.exit(2)
        return  # ctx.exit raises only in standalone mode; explicit return for tests

    # --fallback-cli flag wins; otherwise honour the config's persistent
    # "fallback_cli" key (lets trading-desk runs opt in via their --config).
    if fallback_cli is None:
        config_fallback = config.get("fallback_cli")
        if config_fallback is not None:
            if config_fallback not in _FALLBACK_CLIS:
                console.print(
                    f"[red]Config error:[/red] fallback_cli must be one of "
                    f"{', '.join(_FALLBACK_CLIS)}, got {config_fallback!r}"
                )
                ctx.exit(2)
                return
            fallback_cli = config_fallback

    # Map depth → debate rounds (overridable).
    depth_to_rounds = {"quick": 0, "standard": 1, "deep": 3}
    if debate_rounds is None:
        debate_rounds = depth_to_rounds[depth]
    config["max_debate_rounds"] = debate_rounds
    config["max_risk_discuss_rounds"] = max(1, debate_rounds)

    # Provider preflight: catch auth/eligibility failures with a cheap canary
    # BEFORE the 15-30 minute graph run. Dead providers are remapped to a
    # healthy CLI (explicit --fallback-cli wins; otherwise auto-selected) and
    # every remap is printed + recorded — never silent.
    requested_mapping = dict(config.get("agent_cli_mapping", {}))
    preflight_error: RunError | None = None
    fallback_notes: list[str] = []
    if preflight:
        preflight_error, fallback_notes = _run_preflight(
            console, config, requested_mapping, fallback_cli, strict_providers,
        )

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
    # produces a valid (degraded) report rather than crashing. A failed
    # preflight skips the graph entirely — nothing expensive runs.
    if preflight_error is not None:
        final_state: dict | None = None
        run_error: RunError | None = preflight_error
        console.print(f"[red]Preflight failed:[/red] {preflight_error}")
    else:
        final_state, run_error = _run_graph(config, ticker, trade_date, progress, rep_ctx)
        if run_error is not None:
            console.print(f"[yellow]Graph run degraded:[/yellow] {run_error}")

    # A graph/provider failure must never yield a metadata-only report:
    # derive per-agent outcomes and add a visible "## Run Failure" section
    # with the provider error and recovery instructions.
    agent_statuses: list[AgentResult] | None = None
    if run_error is not None and final_state is None:
        agent_statuses = _derive_failed_agent_statuses(
            dict(config.get("agent_cli_mapping", {})), run_error,
        )
        _add_failure_section(rep_ctx, run_error, agent_statuses)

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

    export_failed = False
    if legacy_only:
        assert output_path is not None
        atomic_write_text(output_path, report)
        console.print(f"\nReport written to [bold]{output_path}[/bold]")
    else:
        artifacts, manifest = _export_artifacts(
            report=report,
            rep_ctx=rep_ctx,
            config=config,
            run_error=run_error,
            issues=issues,
            formats=formats,
            reports_dir=reports_dir or Path("reports"),
            outputs_dir=outputs_dir_opt or Path("outputs"),
            markdown_override=output_path,
            pdf_backend=pdf_backend,
            started_at=started_at,
            depth=depth,
            debate_rounds=debate_rounds,
            config_path=config_path,
            agent_statuses=agent_statuses,
            requested_mapping=requested_mapping,
            fallback_notes=fallback_notes,
        )
        _print_artifacts(console, artifacts, manifest)
        export_failed = bool(manifest.warnings)

    # Exit code wiring per spec §3.4; a failed optional export (html/pdf)
    # degrades to partial success (exit 1) while md/json are retained.
    if run_error and not rep_ctx.final_decision:
        ctx.exit(2)
    if run_error or issues or export_failed:
        ctx.exit(1)
    ctx.exit(0)


#: Config keys whose provider is invoked OUTSIDE agent nodes (e.g. the
#: pre-graph memory reflection uses quick_think_cli). They must be canaried
#: and fallback-remapped too, or a run can die before the first agent.
_THINK_CLI_KEYS = ("quick_think_cli", "deep_think_cli")


def _configured_providers(config: dict[str, Any], mapping: dict[str, str]) -> list[str]:
    """Every provider the active configuration can invoke."""
    providers = set(mapping.values())
    for key in _THINK_CLI_KEYS:
        value = config.get(key)
        if value:
            providers.add(value)
    return sorted(providers)


def _run_preflight(
    console: Console,
    config: dict[str, Any],
    requested_mapping: dict[str, str],
    fallback_cli: str | None,
    strict_providers: bool = False,
) -> tuple[RunError | None, list[str]]:
    """Canary every configured provider; remap dead providers to a healthy one.

    Returns ``(preflight_error, fallback_notes)``. Remapping is never silent:
    it is printed, recorded in result.json/manifest.json, and surfaced on the
    report. Without an explicit ``--fallback-cli``, the target is auto-selected
    as the first canary-healthy provider in ``_FALLBACK_CLIS`` order;
    ``--strict-providers`` restores the old fail-fast behavior. If every
    provider fails the canary, the run aborts before anything expensive runs.
    """
    providers = _configured_providers(config, requested_mapping)
    console.print(f"[dim]Preflight: canary check for {', '.join(providers)}…[/dim]")
    rows = run_canary(providers)
    for row in rows:
        colour = "green" if row.healthy else "red"
        console.print(
            f"  [{colour}]{row.status.value:<10}[/{colour}] {row.name}  {row.detail}"
        )
    failed_rows = [r for r in rows if not r.healthy]
    if not failed_rows:
        return None, []

    failed_names = {r.name for r in failed_rows}
    first = failed_rows[0]
    auto_selected = False
    if fallback_cli is None:
        if strict_providers:
            suggestion = next(
                (c for c in _FALLBACK_CLIS if c not in failed_names), _FALLBACK_CLIS[0]
            )
            console.print(
                f"[red]Provider preflight failed:[/red] {first.name}: {first.detail}\n"
                f"Fix the provider (run [bold]trading-cli doctor --canary[/bold]), "
                f"re-run with [bold]--fallback-cli {suggestion}[/bold] to remap its "
                f"agents explicitly, or drop [bold]--strict-providers[/bold] to let "
                f"the run auto-remap."
            )
            return RunError(
                message=f"provider preflight failed: {first.name}: {first.detail}",
                cli=first.name,
                kind="preflight",
            ), []
        healthy_names = {r.name for r in rows if r.healthy}
        fallback_cli = next(
            (c for c in _FALLBACK_CLIS if c in healthy_names), None
        )
        if fallback_cli is None:
            details = "; ".join(f"{r.name}: {r.detail}" for r in failed_rows)
            console.print(
                f"[red]Provider preflight failed:[/red] every configured provider "
                f"failed the canary — {details}\n"
                f"Fix at least one provider (run "
                f"[bold]trading-cli doctor --canary[/bold]) and re-run."
            )
            return RunError(
                message=(
                    "provider preflight failed: all configured providers failed "
                    f"the canary: {details}"
                ),
                cli=first.name,
                kind="preflight",
            ), []
        auto_selected = True

    if fallback_cli in failed_names:
        return RunError(
            message=(
                f"fallback provider {fallback_cli!r} failed the canary too: "
                f"{next(r.detail for r in failed_rows if r.name == fallback_cli)}"
            ),
            cli=fallback_cli,
            kind="preflight",
        ), []
    if fallback_cli not in {r.name for r in rows}:
        fb_row = run_canary([fallback_cli])[0]
        console.print(
            f"  [{'green' if fb_row.healthy else 'red'}]{fb_row.status.value:<10}"
            f"[/{'green' if fb_row.healthy else 'red'}] {fb_row.name}  {fb_row.detail}"
        )
        if not fb_row.healthy:
            return RunError(
                message=(
                    f"fallback provider {fallback_cli!r} failed the canary: "
                    f"{fb_row.detail}"
                ),
                cli=fallback_cli,
                kind="preflight",
            ), []

    effective = {
        agent: (fallback_cli if cli_name in failed_names else cli_name)
        for agent, cli_name in requested_mapping.items()
    }
    # Replace (don't mutate) — config's nested dict may be shared with
    # DEFAULT_CONFIG via the shallow copy in _load_config.
    config["agent_cli_mapping"] = effective
    remapped = sorted(a for a, c in requested_mapping.items() if c in failed_names)
    # The quick/deep think CLIs are invoked outside agent nodes (pre-graph
    # memory reflection): remap them too or the run dies before any agent.
    remapped_think = []
    for key in _THINK_CLI_KEYS:
        if config.get(key) in failed_names:
            config[key] = fallback_cli
            remapped_think.append(key)
    note = (
        f"provider fallback applied{' (auto-selected)' if auto_selected else ''}: "
        f"{', '.join(sorted(failed_names))} failed the "
        f"canary; remapped {len(remapped)} agent(s) to {fallback_cli!r}: "
        f"{', '.join(remapped)}"
    )
    if remapped_think:
        note += f"; also remapped {', '.join(remapped_think)}"
    console.print(f"[yellow]FALLBACK:[/yellow] {note}")
    return None, [note]


#: JSONL statuses that mean the agent's last call did not succeed.
_LOG_FAIL_STATUSES = {
    "auth_error", "ineligible", "not_found", "exit_error",
    "timeout", "rate_limited", "empty",
}


def _agent_outcomes_from_jsonl(log_path: Path) -> dict[str, str]:
    """Last logged status per agent for THIS process's run log."""
    try:
        lines = log_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    outcomes: dict[str, str] = {}
    for line in lines:
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        agent = rec.get("agent")
        if agent:
            outcomes[str(agent)] = str(rec.get("status", ""))
    return outcomes


def _derive_failed_agent_statuses(
    mapping: dict[str, str], run_error: RunError
) -> list[AgentResult]:
    """completed / failed / skipped per configured agent when the graph aborts.

    Sources: the per-process JSONL call log (which agents actually ran and
    how their last call ended) plus the failure's structured context.
    Preflight failures never ran anything: the failed provider's agents are
    ``failed``, everything else ``skipped``.
    """
    outcomes: dict[str, str] = {}
    if run_error.kind != "preflight":
        try:
            from tradingagents_cli.llm.cli_llm import get_logger

            outcomes = _agent_outcomes_from_jsonl(get_logger().path)
        except Exception:
            outcomes = {}

    statuses: list[AgentResult] = []
    for agent, cli_name in sorted(mapping.items()):
        last = outcomes.get(agent)
        if run_error.kind == "preflight":
            if cli_name == run_error.cli:
                status, error = "failed", str(run_error)
            else:
                status, error = "skipped", None
        elif agent == run_error.agent_label:
            status, error = "failed", str(run_error)
        elif last in _LOG_FAIL_STATUSES:
            status, error = "failed", f"last call status: {last}"
        elif last == "ok":
            status, error = "completed", None
        else:
            status, error = "skipped", None
        statuses.append(AgentResult(name=agent, cli=cli_name, status=status, error=error))
    return statuses


def _add_failure_section(
    rep_ctx: ReportContext,
    run_error: RunError,
    agent_statuses: list[AgentResult],
) -> None:
    """Append the human-readable '## Run Failure' section to the report."""
    def _names(status: str) -> str:
        names = [a.name for a in agent_statuses if a.status == status]
        return ", ".join(f"`{n}`" for n in names) if names else "*none*"

    failed_cli = run_error.cli or "unknown"
    fallback_suggestion = next(
        (c for c in _FALLBACK_CLIS if c != run_error.cli), _FALLBACK_CLIS[0]
    )
    if run_error.agent_label:
        affected = run_error.agent_label
    elif run_error.kind == "preflight":
        affected = "preflight (before any agent ran)"
    else:
        affected = "unattributed call (outside agent nodes)"
    content = "\n".join([
        f"- **Failed provider**: `{failed_cli}`",
        f"- **Affected agent**: `{affected}`",
        f"- **Error**: {run_error.message}",
        f"- **Completed agents**: {_names('completed')}",
        f"- **Failed agents**: {_names('failed')}",
        f"- **Skipped agents**: {_names('skipped')}",
        "",
        "**Recovery** — verify providers, then re-run (optionally with an explicit fallback):",
        "",
        "```",
        "trading-cli doctor --canary",
        f"trading-cli analyze {rep_ctx.ticker} --date {rep_ctx.trade_date} "
        f"--fallback-cli {fallback_suggestion}",
        "```",
    ])
    rep_ctx.add(AgentSection(title="Run Failure", content=content))


def _export_artifacts(
    *,
    report: str,
    rep_ctx: ReportContext,
    config: dict[str, Any],
    run_error: RunError | None,
    issues: list,
    formats: set[str],
    reports_dir: Path,
    outputs_dir: Path,
    markdown_override: Path | None,
    pdf_backend: str,
    started_at: datetime,
    depth: str,
    debate_rounds: int | None,
    config_path: Path | None,
    agent_statuses: list[AgentResult] | None = None,
    requested_mapping: dict[str, str] | None = None,
    fallback_notes: list[str] | None = None,
) -> tuple[ReportArtifacts, RunManifest]:
    """Assemble RunResult from the run state and write all artifacts."""
    ticker, trade_date = rep_ctx.ticker, rep_ctx.trade_date
    run_id = allocate_run_id(ticker, trade_date, reports_dir, outputs_dir)

    if run_error and not rep_ctx.final_decision:
        status = RunStatus.FAILED
    elif run_error or issues:
        status = RunStatus.PARTIAL
    else:
        status = RunStatus.COMPLETE

    if agent_statuses is not None:
        # Graph aborted: per-agent completed/failed/skipped derived from the
        # call log + failure context (never an empty agents list).
        agents = agent_statuses
    else:
        agents = []
        for section in rep_ctx.sections:
            if section.error is not None:
                agent_status, error = "error", section.error
            elif section.content.strip():
                agent_status, error = "ok", None
            else:
                agent_status, error = "empty", None
            agents.append(AgentResult(
                name=section.title, cli=section.cli, status=agent_status, error=error,
            ))

    effective_mapping = dict(config.get("agent_cli_mapping", {}))
    status_by_agent = (
        {a.name: a.status for a in agent_statuses} if agent_statuses else None
    )
    tearsheet_rows = build_tearsheet_rows(
        rep_ctx.agent_texts, effective_mapping, status_by_agent,
    )
    warnings = [f"graph run degraded: {run_error}"] if run_error else []
    warnings.extend(fallback_notes or [])

    result = RunResult(
        run_id=run_id,
        ticker=ticker,
        as_of=trade_date,
        status=status,
        decision=Decision(
            rating=extract_rating(rep_ctx.final_decision),
            text=rep_ctx.final_decision,
        ),
        agents=agents,
        sources=[
            SourceRef(agent=agent, cli=cli_name)
            for agent, cli_name in sorted(rep_ctx.cli_mapping.items())
        ],
        warnings=warnings,
        requested_providers=requested_mapping or effective_mapping,
        effective_providers=effective_mapping,
        tearsheet=tearsheet_rows,
    )

    return export_run(
        report_markdown=report,
        result=result,
        run_config={
            "depth": depth,
            "debate_rounds": debate_rounds,
            "formats": sorted(formats),
            "pdf_backend": pdf_backend,
            "config_path": str(config_path) if config_path else None,
            # Effective out-of-node providers (post-fallback): the memory
            # reflection and any unmapped-agent defaults use these.
            "quick_think_cli": config.get("quick_think_cli"),
            "deep_think_cli": config.get("deep_think_cli"),
        },
        model_assignments=effective_mapping,
        requested_model_assignments=requested_mapping or effective_mapping,
        validation_issues=[issue.value for issue in issues],
        formats=formats,
        reports_dir=reports_dir,
        outputs_dir=outputs_dir,
        project_root=Path.cwd(),
        started_at=started_at,
        markdown_override=markdown_override,
        pdf_backend=pdf_backend,
        provenance={
            "generator": f"trading-cli {__version__}",
            "upstream": "TauricResearch/TradingAgents (vendored; see tradingagents_cli/UPSTREAM.md)",
        },
    )


def _print_artifacts(console: Console, artifacts: ReportArtifacts,
                     manifest: RunManifest) -> None:
    console.print(f"\nRun [bold]{artifacts.run_id}[/bold] artifacts:")
    rows = [
        ("markdown", artifacts.markdown_path),
        ("html", artifacts.html_path),
        ("pdf", artifacts.pdf_path),
        ("result.json", artifacts.result_path),
        ("manifest", artifacts.manifest_path),
    ]
    for label, path in rows:
        if path is not None:
            console.print(f"  {label:<12} [bold]{path}[/bold]")
    for warning in manifest.warnings:
        console.print(f"[yellow]warning:[/yellow] {warning}")
    if (manifest.export_status.get("pdf") == ExportState.SKIPPED
            and "pdf" in (manifest.config.get("formats") or [])):
        console.print(
            "[yellow]note:[/yellow] pdf skipped — no usable PDF backend "
            "(install Chrome/Edge or `pip install trading-cli[pdf]`; "
            "see trading-cli doctor)"
        )


def _apply_final_state(rep_ctx: ReportContext, final_state: dict | None,
                       config: dict[str, Any]) -> None:
    """Translate graph state into report sections + tearsheet agent texts.

    Sections get contract lines stripped (they'd repeat in the appendix);
    ``rep_ctx.agent_texts`` keeps the raw text so the tearsheet extractor
    sees the STANCE/TLDR lines.
    """
    section_map = [
        ("Fundamentals analysis", "fundamentals_analyst", "fundamentals_report"),
        ("Market analysis",        "market_analyst",       "market_report"),
        ("News analysis",          "news_analyst",         "news_report"),
        ("Social media analysis",  "social_media_analyst", "sentiment_report"),
    ]
    cli_map = config.get("agent_cli_mapping", {})
    for title, agent_name, state_key in section_map:
        content = final_state.get(state_key, "") if isinstance(final_state, dict) else ""
        rep_ctx.add(AgentSection(
            title=title, cli=cli_map.get(agent_name),
            content=strip_contract_lines(str(content)),
        ))
    if isinstance(final_state, dict):
        debate = final_state.get("investment_debate_state") or {}
        rep_ctx.add(AgentSection(
            title="Bull vs. bear debate",
            content=strip_contract_lines(str(debate.get("history", ""))),
        ))
        risk = final_state.get("risk_debate_state") or {}
        rep_ctx.add(AgentSection(
            title="Risk discussion",
            content=strip_contract_lines(str(risk.get("history", ""))),
        ))
        rep_ctx.add(AgentSection(
            title="Trader proposal",
            cli=cli_map.get("trader"),
            content=strip_contract_lines(str(final_state.get("trader_investment_plan", ""))),
        ))
        rep_ctx.add(AgentSection(
            title="Portfolio manager decision",
            cli=cli_map.get("portfolio_manager"),
            content=str(final_state.get("final_trade_decision", "")),
        ))
        rep_ctx.agent_texts = {
            "fundamentals_analyst": str(final_state.get("fundamentals_report", "") or ""),
            "market_analyst": str(final_state.get("market_report", "") or ""),
            "news_analyst": str(final_state.get("news_report", "") or ""),
            "social_media_analyst": str(final_state.get("sentiment_report", "") or ""),
            "bull_researcher": str(debate.get("bull_history", "") or ""),
            "bear_researcher": str(debate.get("bear_history", "") or ""),
            "research_manager": str(final_state.get("investment_plan", "") or ""),
            "trader": str(final_state.get("trader_investment_plan", "") or ""),
            "aggressive_debator": str(risk.get("aggressive_history", "") or ""),
            "conservative_debator": str(risk.get("conservative_history", "") or ""),
            "neutral_debator": str(risk.get("neutral_history", "") or ""),
            "portfolio_manager": str(final_state.get("final_trade_decision", "") or ""),
        }


def _run_graph(
    config: dict[str, Any],
    ticker: str,
    trade_date: str,
    progress: ProgressStreamer,
    rep_ctx: ReportContext,
) -> tuple[dict | None, RunError | None]:
    """Run the TradingAgents graph; return (final_state, error_or_None).

    Wrapped in a top-level try so a missing transitive dep produces a
    soft failure (degraded report) rather than a stack trace. Provider
    failures (CliError subclasses) carry ``cli``/``agent`` context which is
    propagated into the RunError for the failure report.
    """
    from tradingagents_cli.llm.invoker import redact_secrets

    try:
        from tradingagents_cli.graph.trading_graph import TradingAgentsGraph
    except ImportError as exc:
        return None, RunError(
            f"failed to import TradingAgentsGraph: {exc}", kind="import_error"
        )

    try:
        graph = TradingAgentsGraph(config=config)
    except Exception as exc:  # broad: yfinance/network/etc.
        return None, RunError(
            f"graph init failed: {type(exc).__name__}: {redact_secrets(str(exc))}",
            kind="init_error",
        )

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
        # CliError subclasses carry .cli/.agent; other exceptions don't.
        failed_cli = getattr(exc, "cli", None)
        failed_agent = getattr(exc, "agent", None)
        return None, RunError(
            f"graph run failed: {type(exc).__name__}: {redact_secrets(str(exc))}",
            cli=failed_cli,
            agent_label=failed_agent,
            kind="provider_error" if failed_cli else "graph_error",
        )

    # Translate state into report sections.
    _apply_final_state(rep_ctx, final_state, config)
    return (final_state if isinstance(final_state, dict) else None), None


def _extract_decision(final_state: dict | None) -> str:
    if not final_state:
        return ""
    return str(final_state.get("final_trade_decision", "")).strip()


@cli.command()
@click.option("--canary", is_flag=True, default=False,
               help="Send a tiny end-to-end prompt to each provider in the active "
                    "config to verify auth/eligibility (one real model call each).")
@click.option("--config", "config_path", type=click.Path(exists=True, dir_okay=False, path_type=Path),
               default=None,
               help="Config whose agent_cli_mapping decides which providers to canary.")
@click.pass_context
def doctor(ctx: click.Context, canary: bool, config_path: Path | None) -> None:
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
    # Optional PDF backends: informational only — never affects the exit code.
    pdf_rows = pdf_backend_checks()
    for row in pdf_rows:
        color = "green" if row.healthy else "yellow"
        table.add_row(f"PDF {row.name}", f"[{color}]{row.status.value}[/{color}]", row.detail)
    console.print(table)

    if not any(r.healthy for r in pdf_rows):
        console.print(
            "[yellow]NOTE:[/yellow] PDF export is unavailable (optional). "
            "Install the extra with [bold]pip install 'trading-cli[pdf]'[/bold] "
            "or install Chrome/Edge to use --formats pdf."
        )

    if is_codex_on_native_windows(cli_rows):
        console.print(
            "[yellow]NOTE:[/yellow] OpenAI Codex CLI on native Windows is "
            "documented as experimental and may require WSL. If you hit "
            "issues with the codex provider, consider running under WSL."
        )

    exit_code = doctor_exit_code(cli_rows, dir_rows)

    if canary:
        try:
            cfg = _load_config(config_path)
        except Exception as exc:
            console.print(f"[red]Config error:[/red] {exc}")
            ctx.exit(2)
            return
        providers = _configured_providers(cfg, dict(cfg.get("agent_cli_mapping", {})))
        console.print(
            f"\nCanary: one tiny prompt per configured provider "
            f"({', '.join(providers)}) — verifies auth/eligibility end-to-end."
        )
        canary_rows = run_canary(providers)
        canary_table = Table(title="provider canary")
        canary_table.add_column("Provider")
        canary_table.add_column("Status")
        canary_table.add_column("Detail")
        for row in canary_rows:
            colour = "green" if row.healthy else "red"
            canary_table.add_row(
                row.name, f"[{colour}]{row.status.value}[/{colour}]", row.detail
            )
        console.print(canary_table)
        if not all(r.healthy for r in canary_rows):
            exit_code = max(exit_code, 1)

    ctx.exit(exit_code)


@cli.command()
@click.option("--mode", type=click.Choice(["cli", "api"]), default=None,
               help="Connection mode: provider CLIs (subscription login) or API keys.")
@click.option("--provider", default=None,
               help="Provider name (cli mode: claude|codex|gemini; api mode: "
                    "openai, anthropic, google, ollama, openrouter, xai, "
                    "deepseek, qwen, glm, azure).")
@click.option("--quick-model", "quick", default=None,
               help="Quick-think model (api mode) or CLI name (cli mode).")
@click.option("--deep-model", "deep", default=None,
               help="Deep-think model (api mode) or CLI name (cli mode).")
@click.option("--api-key-env", "api_key_env", default=None, metavar="VAR",
               help="Read the API key from this env var (values are never flags).")
@click.option("--base-url", "base_url", default=None,
               help="Override the provider base URL (e.g. a local Ollama).")
@click.option("--verify/--no-verify", "verify", default=True, show_default=True,
               help="Validate the chosen provider with one tiny live call.")
@click.option("--yes", "assume_yes", is_flag=True, default=False,
               help="Non-interactive: fail instead of prompting.")
@click.pass_context
def setup(ctx: click.Context, mode: str | None, provider: str | None,
          quick: str | None, deep: str | None, api_key_env: str | None,
          base_url: str | None, verify: bool, assume_yes: bool) -> None:
    """Guided setup: choose your AI provider (CLI login or API key)."""
    console = _make_console()
    if assume_yes or not _is_interactive():
        if not mode or not provider:
            raise click.UsageError(
                "Non-interactive setup needs --mode and --provider "
                "(add --quick-model/--deep-model for providers without a catalog).")
        from trading_cli.setup.wizard import run_noninteractive

        ctx.exit(run_noninteractive(
            console, mode=mode, provider=provider, quick=quick, deep=deep,
            api_key_env=api_key_env, base_url=base_url, verify=verify))
    from trading_cli.setup.wizard import run_wizard

    ctx.exit(run_wizard(console, verify=verify))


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
