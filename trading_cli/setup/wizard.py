"""Setup flows: config builders, interactive wizard, non-interactive path."""

from __future__ import annotations

import os

import click
from rich.console import Console
from rich.table import Table

from trading_cli.doctor import HealthResult, canary_check
from trading_cli.setup.probes import (
    API_KEY_ENV,
    AZURE_EXTRA_ENV,
    ProviderStatus,
    launch_login,
    probe_clis,
    validate_api_live,
)
from trading_cli.setup.store import (
    env_file_path,
    write_env_entry,
    write_user_config,
)
from tradingagents_cli.llm_clients.model_catalog import MODEL_OPTIONS, get_model_options

#: The 12 upstream agent identifiers (mirrors tradingagents_cli.llm.config.AgentName).
AGENT_KEYS = (
    "fundamentals_analyst", "market_analyst", "news_analyst",
    "social_media_analyst", "bull_researcher", "bear_researcher",
    "research_manager", "trader", "aggressive_debator",
    "conservative_debator", "neutral_debator", "portfolio_manager",
)

#: Agents that use the deep-think choice in advanced mode (matches graph
#: setup: research_manager + portfolio_manager get deep_thinking_llm).
DEEP_AGENTS = ("research_manager", "portfolio_manager")

CLI_PROVIDERS = ("claude", "codex", "gemini")
CURATED_API = ("openai", "anthropic", "google", "ollama", "openrouter")
MORE_API = ("xai", "deepseek", "qwen", "glm", "azure")


def build_cli_config(quick_cli: str, deep_cli: str) -> dict:
    """CLI-mode config: deep agents get deep_cli, the rest quick_cli."""
    return {
        "llm_provider": "cli",
        "quick_think_cli": quick_cli,
        "deep_think_cli": deep_cli,
        "agent_cli_mapping": {
            agent: (deep_cli if agent in DEEP_AGENTS else quick_cli)
            for agent in AGENT_KEYS
        },
    }


def build_api_config(provider: str, quick_model: str, deep_model: str,
                     base_url: str | None = None) -> dict:
    cfg = {
        "llm_provider": provider,
        "quick_think_llm": quick_model,
        "deep_think_llm": deep_model,
    }
    if base_url:
        cfg["backend_url"] = base_url
    return cfg


def default_models(provider: str) -> tuple[str | None, str | None]:
    """Catalog top picks (quick, deep); (None, None) when no catalog exists."""
    if provider not in MODEL_OPTIONS:
        return None, None
    return (get_model_options(provider, "quick")[0][1],
            get_model_options(provider, "deep")[0][1])


def _save(console: Console, cfg: dict) -> None:
    path = write_user_config(cfg)
    console.print(f"Saved setup to [bold]{path}[/bold].")
    console.print("Try: [bold]trading-cli analyze NVDA --date 2026-07-03[/bold]")


def _render_cli_table(console: Console, statuses: list[ProviderStatus]) -> None:
    table = Table(title="Provider CLIs")
    table.add_column("#")
    table.add_column("CLI")
    table.add_column("Status")
    for i, st in enumerate(statuses, start=1):
        if not st.installed:
            status = f"[red]not installed[/red] — {st.detail}"
        elif st.responding:
            status = "[green]logged in & responding[/green]"
        elif st.needs_login:
            status = f"[yellow]not logged in — enter L {i} to log in[/yellow]"
        else:
            status = f"[red]not responding[/red] ({st.detail[:80]})"
        table.add_row(str(i), st.name, status)
    console.print(table)


def _pick_cli(console: Console) -> str | None:
    """Status table + selection loop. Returns a CLI name or None (abort)."""
    statuses = probe_clis()
    while True:
        _render_cli_table(console, statuses)
        raw = click.prompt(
            "Pick your provider [1-3], 'L <n>' to log in, R to refresh, Q to quit",
            default="", show_default=False).strip().lower()
        if raw in ("q", "quit"):
            return None
        if raw in ("r", "refresh"):
            statuses = probe_clis()
            continue
        if raw.startswith("l"):
            rest = raw[1:].strip()
            if rest.isdigit() and 1 <= int(rest) <= len(statuses):
                target = statuses[int(rest) - 1]
                if not target.installed:
                    console.print(
                        f"[red]{target.name} is not installed:[/red] {target.detail}")
                    continue
                console.print(f"Launching login for [bold]{target.name}[/bold]…")
                rc = launch_login(target.name)
                if rc != 0:
                    console.print(f"[yellow]login exited with code {rc}[/yellow]")
                statuses = probe_clis()
            continue
        if raw.isdigit() and 1 <= int(raw) <= len(statuses):
            chosen = statuses[int(raw) - 1]
            if chosen.responding:
                return chosen.name
            console.print(
                f"[yellow]{chosen.name} isn't responding yet[/yellow] — "
                f"log in first (L {raw}) or pick another provider.")
            continue
        console.print("Enter 1-3, 'L <n>', R, or Q.")


def _pick_from(console: Console, title: str, options: list[str]) -> str | None:
    """Numbered menu; returns the chosen option, or None on q/quit."""
    while True:
        for i, name in enumerate(options, start=1):
            console.print(f"  {i}. {name}")
        raw = click.prompt(title, default="", show_default=False).strip().lower()
        if raw in ("q", "quit"):
            return None
        if raw.isdigit() and 1 <= int(raw) <= len(options):
            return options[int(raw) - 1]
        console.print(f"Enter 1-{len(options)} or Q.")


def _pick_model(console: Console, provider: str, mode: str, current: str) -> str:
    options = get_model_options(provider, mode) if provider in MODEL_OPTIONS else []
    for i, (label, _value) in enumerate(options, start=1):
        console.print(f"  {i}. {label}")
    raw = click.prompt(f"{mode}-think model", default=current).strip()
    if raw.isdigit() and options and 1 <= int(raw) <= len(options):
        return options[int(raw) - 1][1]
    return raw


def _cancelled(console: Console) -> int:
    console.print("Setup cancelled — nothing was changed.")
    return 1


def run_wizard(console: Console, verify: bool = True) -> int:
    """Interactive setup (spec §5.2). Returns exit code 0/1."""
    try:
        console.print("[bold]Welcome — let's set up your AI provider.[/bold] (~2 minutes)")
        console.print("  1. CLI subscriptions — use the claude/codex/gemini apps "
                      "you're logged into (no API keys)")
        console.print("  2. API keys — direct API access (pay-per-token)")
        mode = click.prompt("How will you connect?", type=click.Choice(["1", "2"]))

        if mode == "1":
            main_cli = _pick_cli(console)
            if main_cli is None:
                return _cancelled(console)
            quick_cli = deep_cli = main_cli
            if click.confirm("Advanced: pick quick-think and deep-think CLIs "
                             "separately?", default=False):
                names = list(CLI_PROVIDERS)
                q = _pick_from(console, "quick-think CLI [1-3]", names)
                d = _pick_from(console, "deep-think CLI [1-3]", names)
                if q is None or d is None:
                    return _cancelled(console)
                quick_cli, deep_cli = q, d
            summary = (f"mode=cli  quick={quick_cli}  deep={deep_cli}  "
                       f"(all 12 agents mapped)")
            if not click.confirm(f"Save this setup?  {summary}", default=True):
                return _cancelled(console)
            if verify:
                for name in sorted({quick_cli, deep_cli}):
                    row = canary_check(name, timeout_s=30.0)
                    if row.status != HealthResult.OK:
                        console.print(f"[red]{name} failed verification:[/red] {row.detail}")
                        return 1
            _save(console, build_cli_config(quick_cli, deep_cli))
            return 0

        # API mode ---------------------------------------------------------
        menu = list(CURATED_API) + ["more…"]
        chosen = _pick_from(console, "Provider [number]", menu)
        if chosen is None:
            return _cancelled(console)
        if chosen == "more…":
            chosen = _pick_from(console, "Provider [number]", list(MORE_API))
            if chosen is None:
                return _cancelled(console)
        provider = chosen

        base_url = None
        if provider == "ollama":
            base_url = click.prompt("Ollama URL",
                                    default="http://localhost:11434/v1")

        # Key entries are buffered here and written only at save time, so an
        # abort at the summary leaves the env file untouched (spec §6.6).
        pending_env: dict[str, str] = {}
        key_var = API_KEY_ENV[provider]
        if key_var is not None:
            if os.environ.get(key_var) and click.confirm(
                    f"{key_var} is already set — keep it?", default=True):
                pass
            else:
                value = click.prompt(f"Paste your {key_var}", hide_input=True)
                pending_env[key_var] = value
                os.environ.setdefault(key_var, value)
            if provider == "azure":
                for extra in AZURE_EXTRA_ENV:
                    entered = click.prompt(extra, default=os.environ.get(extra, ""))
                    if entered:
                        pending_env[extra] = entered
                        os.environ.setdefault(extra, entered)

        quick_model, deep_model = default_models(provider)
        if quick_model is None:
            quick_model = click.prompt(f"{provider} quick-think model name")
            deep_model = click.prompt(f"{provider} deep-think model name",
                                      default=quick_model)
        if click.confirm("Advanced: choose quick/deep models from the catalog?",
                         default=False):
            quick_model = _pick_model(console, provider, "quick", quick_model)
            deep_model = _pick_model(console, provider, "deep", deep_model)

        summary = f"mode=api  provider={provider}  quick={quick_model}  deep={deep_model}"
        if not click.confirm(f"Save this setup?  {summary}", default=True):
            return _cancelled(console)
        if verify:
            row = validate_api_live(provider, deep_model, base_url)
            if row.status != HealthResult.OK:
                if row.detail.startswith("sdk missing"):
                    console.print(f"[yellow]note:[/yellow] {row.detail}")
                else:
                    console.print(f"[red]{provider} failed verification:[/red] {row.detail}")
                    return 1
        for var, value in pending_env.items():
            write_env_entry(var, value)
        _save(console, build_api_config(provider, quick_model, deep_model, base_url))
        return 0
    except (KeyboardInterrupt, click.Abort, EOFError):
        return _cancelled(console)


def run_noninteractive(console: Console, *, mode: str, provider: str,
                       quick: str | None = None, deep: str | None = None,
                       api_key_env: str | None = None,
                       base_url: str | None = None, verify: bool = True) -> int:
    """Flag-driven setup. Returns process exit code (0 ok, 1 failed)."""
    if mode == "cli":
        if provider not in CLI_PROVIDERS:
            raise click.UsageError(
                f"--provider must be one of {', '.join(CLI_PROVIDERS)} in cli mode")
        quick_cli = quick or provider
        deep_cli = deep or provider
        if verify:
            for name in sorted({quick_cli, deep_cli}):
                row = canary_check(name, timeout_s=30.0)
                if row.status != HealthResult.OK:
                    console.print(f"[red]{name} failed verification:[/red] {row.detail}")
                    return 1
        _save(console, build_cli_config(quick_cli, deep_cli))
        return 0

    # API mode ------------------------------------------------------------
    if provider not in API_KEY_ENV:
        raise click.UsageError(
            f"--provider must be one of {', '.join(sorted(API_KEY_ENV))} in api mode")
    cat_quick, cat_deep = default_models(provider)
    quick_model = quick or cat_quick
    deep_model = deep or cat_deep
    if not quick_model or not deep_model:
        raise click.UsageError(
            f"{provider} has no model catalog — pass --quick-model and --deep-model")

    key_var = API_KEY_ENV[provider]
    if key_var is not None:
        source_var = api_key_env or key_var
        value = os.environ.get(source_var)
        if not value:
            console.print(
                f"[red]No API key found:[/red] set {source_var} (or pass "
                f"--api-key-env VAR), then re-run. Key values are never "
                f"accepted as flags.")
            return 1
        write_env_entry(key_var, value)
        console.print(f"Stored {key_var} in [bold]{env_file_path()}[/bold].")

    if verify:
        row = validate_api_live(provider, deep_model, base_url)
        if row.status != HealthResult.OK:
            if row.detail.startswith("sdk missing"):
                console.print(f"[yellow]note:[/yellow] {row.detail}")
            else:
                console.print(f"[red]{provider} failed verification:[/red] {row.detail}")
                return 1

    _save(console, build_api_config(provider, quick_model, deep_model, base_url))
    return 0
