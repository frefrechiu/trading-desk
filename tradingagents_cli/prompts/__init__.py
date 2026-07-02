"""Externalized agent prompts (Markdown) and their loader.

See :mod:`tradingagents_cli.prompts.loader` for the file format. Prompt
*text* lives here; tools, state transitions, and schemas stay in Python.
"""

from tradingagents_cli.prompts.loader import (
    PromptError,
    PromptTemplate,
    load_prompt,
    parse_prompt,
)

__all__ = ["PromptError", "PromptTemplate", "load_prompt", "parse_prompt"]

#: Every prompt file shipped with the package, used by tests to verify that
#: each agent prompt loads from package resources (including built wheels).
ALL_PROMPT_FILES = (
    "analysts/collaboration.md",
    "analysts/market.md",
    "analysts/fundamentals.md",
    "analysts/news.md",
    "analysts/social.md",
    "researchers/bull.md",
    "researchers/bear.md",
    "risk/aggressive.md",
    "risk/conservative.md",
    "risk/neutral.md",
    "managers/research.md",
    "managers/portfolio.md",
    "trader.md",
)
