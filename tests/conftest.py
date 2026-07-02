"""Shared pytest fixtures."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

FIXTURES_DIR = Path(__file__).parent / "fixtures"
FAKE_BIN_DIR = FIXTURES_DIR / "bin"


@pytest.fixture(autouse=True)
def _reset_singletons() -> None:
    """Reset module-level singletons between tests so logger files don't leak."""
    from tradingagents_cli.llm import cli_llm

    cli_llm.reset_singletons_for_tests()
    yield
    cli_llm.reset_singletons_for_tests()


@pytest.fixture(autouse=True)
def _fake_pdf_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    """PDF is in DEFAULT_FORMATS: default-format CLI tests must not launch a
    real Edge/Chrome. Backend-logic tests patch the pdf module directly
    (tests/test_exporters_pdf.py) or override this patch locally."""
    from trading_cli.exporters.pdf import PdfOutcome

    def fake_export_pdf(html_path, dest, backend="auto", timeout_s=120.0):
        Path(dest).write_bytes(b"%PDF-1.7\nfake\n")
        return PdfOutcome(True, "fake")

    monkeypatch.setattr("trading_cli.exporters.export_pdf", fake_export_pdf)
    # The backend-absence probe runs before export_pdf; patch it "present" so
    # default-format tests hit the fake exporter above identically on every
    # machine, including ones with no real Chrome/Edge/weasyprint installed.
    monkeypatch.setattr("trading_cli.exporters.find_chromium", lambda: "fake-chrome")
    monkeypatch.setattr("trading_cli.exporters.weasyprint_available", lambda: None)


@pytest.fixture(autouse=True)
def _isolated_tradingagents_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Point $TRADINGAGENTS_HOME at a tmp dir for every test.

    Protects the suite from a developer's real ~/.tradingagents/config.json
    (which would silently change defaults under test) and protects the
    developer's real config from tests that write setup files.
    """
    home = tmp_path / "tradingagents-home"
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(home))
    return home


@pytest.fixture
def fake_cli_path() -> Path:
    """PATH-prepended directory containing fake claude/codex/gemini shims."""
    return FAKE_BIN_DIR


@pytest.fixture
def with_fake_cli(monkeypatch: pytest.MonkeyPatch, fake_cli_path: Path) -> Path:
    """Prepend the fake-CLI bin dir to PATH so subprocess.Popen finds the shims."""
    new_path = str(fake_cli_path) + os.pathsep + os.environ.get("PATH", "")
    monkeypatch.setenv("PATH", new_path)
    return fake_cli_path


@pytest.fixture
def fixture_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Set FAKE_CLI_FIXTURE pointing at a default success fixture."""
    fixture_path = tmp_path / "fixture.json"
    fixture_path.write_text(
        '{"stdout": "FAKE_OK\\n", "stderr": "", "exit_code": 0}',
        encoding="utf-8",
    )
    monkeypatch.setenv("FAKE_CLI_FIXTURE", str(fixture_path))
    return fixture_path


@pytest.fixture
def tmp_log_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    log_dir = tmp_path / "logs"
    log_dir.mkdir(exist_ok=True)
    return log_dir
