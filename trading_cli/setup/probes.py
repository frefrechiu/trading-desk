"""Provider readiness probes for the setup wizard.

CLI providers are probed with the doctor's existing checks: ``health_check``
(installed/launchable) then ``canary_check`` (real one-prompt auth probe).
A canary failure whose detail matches the invoker's auth keywords renders
as "not logged in" — the wizard's ``L`` action launches the real login flow.
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
from dataclasses import dataclass

from trading_cli.doctor import CheckRow, HealthResult, canary_check, health_check
from tradingagents_cli.llm.invoker import _AUTH_KEYWORDS

#: argv AFTER the resolved executable. gemini logs in via its OAuth flow on
#: a bare interactive launch (user exits after authenticating).
LOGIN_ARGS: dict[str, list[str]] = {
    "claude": ["/login"],
    "codex": ["login"],
    "gemini": [],
}

INSTALL_HINTS: dict[str, str] = {
    "claude": "see https://docs.anthropic.com/en/docs/claude-code/setup",
    "codex": "npm install -g @openai/codex",
    "gemini": "npm install -g @google/gemini-cli",
}

#: provider -> API key env var (None: no key needed).
API_KEY_ENV: dict[str, str | None] = {
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "google": "GOOGLE_API_KEY",
    "ollama": None,
    "openrouter": "OPENROUTER_API_KEY",
    "xai": "XAI_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY",
    "qwen": "DASHSCOPE_API_KEY",
    "glm": "ZHIPU_API_KEY",
    "azure": "AZURE_OPENAI_API_KEY",
}

#: Azure needs more than a key (AzureChatOpenAI resolves these itself).
AZURE_EXTRA_ENV = ("AZURE_OPENAI_ENDPOINT", "OPENAI_API_VERSION")

#: provider -> SDK module to probe before a live validation call.
SDK_MODULES: dict[str, str] = {
    "anthropic": "langchain_anthropic",
    "google": "langchain_google_genai",
    **{p: "langchain_openai" for p in (
        "openai", "ollama", "openrouter", "xai", "deepseek", "qwen", "glm", "azure",
    )},
}

_API_INSTALL_HINT = 'pip install "trading-cli[api]"'


@dataclass
class ProviderStatus:
    """One CLI provider's readiness, as shown in the wizard table."""

    name: str
    installed: bool
    responding: bool
    needs_login: bool
    detail: str = ""


def probe_cli(name: str, timeout_s: float = 30.0) -> ProviderStatus:
    """Classify one CLI: not installed / responding / needs login / broken."""
    installed = health_check(name).status != HealthResult.NOT_FOUND
    if not installed:
        return ProviderStatus(name, False, False, False,
                              INSTALL_HINTS.get(name, "not on PATH"))
    row = canary_check(name, timeout_s=timeout_s)
    if row.healthy:
        return ProviderStatus(name, True, True, False, row.detail)
    low = row.detail.lower()
    needs_login = any(k in low for k in _AUTH_KEYWORDS)
    return ProviderStatus(name, True, False, needs_login, row.detail)


def probe_clis(names: tuple[str, ...] = ("claude", "codex", "gemini"),
               timeout_s: float = 30.0) -> list[ProviderStatus]:
    return [probe_cli(name, timeout_s=timeout_s) for name in names]


def launch_login(name: str) -> int:
    """Run the provider's login flow with inherited stdio (fully interactive).

    Deliberately NOT the invoker's piped/hidden-window launch pattern:
    OAuth flows print URLs and prompt the user.
    """
    exe = shutil.which(name)
    if exe is None:
        return -1
    return subprocess.call([exe, *LOGIN_ARGS.get(name, [])])


def sdk_available(provider: str) -> bool:
    return importlib.util.find_spec(SDK_MODULES[provider]) is not None


def validate_api_live(provider: str, model: str,
                      base_url: str | None = None) -> CheckRow:
    """One tiny live call to validate provider+model+key. Never raises."""
    if not sdk_available(provider):
        return CheckRow(provider, HealthResult.ERROR,
                        f"sdk missing — {_API_INSTALL_HINT} (validation skipped; "
                        f"trading-cli doctor re-checks later)")
    try:
        from tradingagents_cli.llm_clients import create_llm_client

        reply = create_llm_client(provider, model, base_url).get_llm().invoke(
            "Reply with the single word OK.")
        return CheckRow(provider, HealthResult.OK,
                        f"responded ({len(str(reply.content))} chars)")
    except Exception as exc:  # SDK exceptions vary per provider — never raise
        return CheckRow(provider, HealthResult.ERROR, str(exc)[:300])
