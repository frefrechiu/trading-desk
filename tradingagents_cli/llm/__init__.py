"""CLI-backed LangChain LLM wrappers and supporting utilities.

This package wraps the local `claude`, `codex`, and `gemini` CLIs as
`langchain_core.language_models.llms.LLM` subclasses so the upstream
TradingAgents LangGraph can dispatch each agent to a different CLI without
any LLM API call.
"""

from tradingagents_cli.llm.cli_llm import (
    ClaudeCLILLM,
    CodexCLILLM,
    GeminiCLILLM,
    build_llm_registry,
    reset_singletons_for_tests,
)
from tradingagents_cli.llm.config import AppConfig, AgentName, CliName
from tradingagents_cli.llm.invoker import (
    CircuitBreaker,
    CliAuthError,
    CliEmptyOutputError,
    CliError,
    CliExitError,
    CliInvoker,
    CliRateLimitError,
    CliTimeoutError,
    CliUnavailableError,
    sanitize_output,
)
from tradingagents_cli.llm.logger import JsonlLogger

__all__ = [
    "ClaudeCLILLM",
    "CodexCLILLM",
    "GeminiCLILLM",
    "build_llm_registry",
    "reset_singletons_for_tests",
    "AppConfig",
    "AgentName",
    "CliName",
    "CircuitBreaker",
    "CliInvoker",
    "JsonlLogger",
    "sanitize_output",
    "CliError",
    "CliAuthError",
    "CliRateLimitError",
    "CliTimeoutError",
    "CliEmptyOutputError",
    "CliExitError",
    "CliUnavailableError",
]
