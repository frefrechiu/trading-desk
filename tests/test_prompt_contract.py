"""STANCE/TLDR closing contract present in free-text prompts (spec §5.1)."""

import pytest

from tradingagents_cli.prompts import load_prompt

CONTRACT_FILES = [
    "analysts/collaboration.md",
    "researchers/bull.md",
    "researchers/bear.md",
    "risk/aggressive.md",
    "risk/conservative.md",
    "risk/neutral.md",
]

STRUCTURED_FILES = ["managers/portfolio.md", "managers/research.md"]


@pytest.mark.parametrize("relpath", CONTRACT_FILES)
def test_contract_lines_present(relpath: str) -> None:
    body = load_prompt(relpath).body
    assert "STANCE:" in body, relpath
    assert "TLDR:" in body, relpath


@pytest.mark.parametrize("relpath", STRUCTURED_FILES)
def test_structured_agents_have_no_contract(relpath: str) -> None:
    # Their stance derives from **Recommendation**/**Rating** fields; a
    # duplicate contract would double-report (plan: spec deviation 1).
    assert "STANCE:" not in load_prompt(relpath).body, relpath
