"""Default configuration for TradingAgents.

Vendored from TauricResearch/TradingAgents and APPENDED with CLI dispatch
keys for the multi-CLI fork. See ``tradingagents_cli/UPSTREAM.md`` for provenance.
"""

import os

_TRADINGAGENTS_HOME = os.path.join(os.path.expanduser("~"), ".tradingagents")

DEFAULT_CONFIG = {
    "project_dir": os.path.abspath(os.path.join(os.path.dirname(__file__), ".")),
    "results_dir": os.getenv(
        "TRADINGAGENTS_RESULTS_DIR", os.path.join(_TRADINGAGENTS_HOME, "logs")
    ),
    "data_cache_dir": os.getenv(
        "TRADINGAGENTS_CACHE_DIR", os.path.join(_TRADINGAGENTS_HOME, "cache")
    ),
    "memory_log_path": os.getenv(
        "TRADINGAGENTS_MEMORY_LOG_PATH",
        os.path.join(_TRADINGAGENTS_HOME, "memory", "trading_memory.md"),
    ),
    "memory_log_max_entries": None,
    # ----------------------------------------------------------------------
    # CLI-dispatch fork additions (begin)
    # ----------------------------------------------------------------------
    # Switch the default provider to "cli" so a fresh install dispatches to
    # local claude/codex/gemini CLIs instead of needing OpenAI API keys.
    "llm_provider": "cli",
    # Picks which CLI handles deep-thinking nodes (research_manager,
    # portfolio_manager) and which handles quick-thinking nodes (analysts,
    # researchers, trader, risk debators). Per-agent overrides via
    # agent_cli_mapping below take precedence.
    "deep_think_cli": "claude",
    # codex (the OpenAI/ChatGPT CLI) replaced gemini here 2026-07-02: Google
    # retired Gemini Code Assist for individuals (Antigravity migration), so
    # gemini-by-default produced dead runs. gemini stays *supported* for
    # users with working setups — set it back via a --config overlay.
    "quick_think_cli": "codex",
    "deep_timeout": 600,
    "quick_timeout": 180,
    # Per-agent CLI dispatch. Keys are upstream agent identifiers (NOT the
    # spec's simplified names — see README "Agent → CLI mapping" for the
    # spec→upstream rename table).
    "agent_cli_mapping": {
        "fundamentals_analyst": "claude",   # synthesis-heavy
        "market_analyst":       "codex",    # numeric / indicator-heavy
        "news_analyst":         "codex",    # long news context
        "social_media_analyst": "codex",    # long social-media context
        "bull_researcher":      "claude",
        "bear_researcher":      "codex",    # deliberately different model for diversity
        "research_manager":     "claude",
        "trader":               "claude",
        "aggressive_debator":   "codex",    # differs from conservative (claude) for diversity
        "conservative_debator": "claude",
        "neutral_debator":      "codex",
        "portfolio_manager":    "claude",   # final decision
    },
    # When True (default), unmapped agents raise at config load time. Set to
    # False to silently fall back to deep_think_cli (not recommended).
    "agent_cli_mapping_strict": True,
    # Persistent equivalent of `analyze --fallback-cli`: when a configured
    # provider fails the preflight canary, remap its agents to this CLI
    # (loudly, recorded in result.json/manifest.json). None disables fallback;
    # the --fallback-cli flag overrides this key. Useful for trading-desk
    # runs, which pass their --config file through to trading-cli.
    "fallback_cli": None,
    # ----------------------------------------------------------------------
    # CLI-dispatch fork additions (end)
    # ----------------------------------------------------------------------
    # Legacy LLM model names — only used when llm_provider != "cli".
    "deep_think_llm": "gpt-5.4",
    "quick_think_llm": "gpt-5.4-mini",
    "backend_url": None,
    "google_thinking_level": None,
    "openai_reasoning_effort": None,
    "anthropic_effort": None,
    "checkpoint_enabled": False,
    "output_language": "English",
    "max_debate_rounds": 1,
    "max_risk_discuss_rounds": 1,
    "max_recur_limit": 100,
    "data_vendors": {
        "core_stock_apis": "yfinance",
        "technical_indicators": "yfinance",
        "fundamental_data": "yfinance",
        "news_data": "yfinance",
    },
    "tool_vendors": {},
}
