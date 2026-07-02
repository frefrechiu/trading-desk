"""Setup flows: config builders + non-interactive path (interactive: Task 4)."""

from __future__ import annotations

import os

import click
from rich.console import Console

from trading_cli.doctor import HealthResult, canary_check
from trading_cli.setup.probes import (
    API_KEY_ENV,
    AZURE_EXTRA_ENV,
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


def run_wizard(console: Console, verify: bool = True) -> int:
    raise NotImplementedError("interactive wizard lands in the next task")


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
