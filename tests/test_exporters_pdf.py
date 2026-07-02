"""PDF exporter: signature checks, backend resolution, graceful failure."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from trading_cli.exporters import pdf as pdf_mod
from trading_cli.exporters.pdf import (
    PdfOutcome,
    export_pdf,
    find_chromium,
    pdf_signature_ok,
)


@pytest.fixture
def html_file(tmp_path: Path) -> Path:
    p = tmp_path / "report.html"
    p.write_text("<!DOCTYPE html><html><body>x</body></html>", encoding="utf-8")
    return p


class TestSignature:
    def test_valid_pdf_signature(self, tmp_path: Path) -> None:
        p = tmp_path / "ok.pdf"
        p.write_bytes(b"%PDF-1.7\nrest of file")
        assert pdf_signature_ok(p)

    def test_invalid_signature(self, tmp_path: Path) -> None:
        p = tmp_path / "bad.pdf"
        p.write_bytes(b"<html>not a pdf</html>")
        assert not pdf_signature_ok(p)

    def test_missing_file(self, tmp_path: Path) -> None:
        assert not pdf_signature_ok(tmp_path / "absent.pdf")


class TestFindChromium:
    def test_env_override_wins(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = tmp_path / "my-chrome.exe"
        fake.write_bytes(b"")
        monkeypatch.setenv("TRADING_CLI_CHROMIUM", str(fake))
        assert find_chromium() == str(fake)

    def test_env_override_ignored_when_missing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("TRADING_CLI_CHROMIUM", str(tmp_path / "nope.exe"))
        # Falls through to PATH/well-known lookups; must not return the bogus path.
        assert find_chromium() != str(tmp_path / "nope.exe")


class TestExportPdf:
    def test_unknown_backend_rejected(self, html_file: Path, tmp_path: Path) -> None:
        outcome = export_pdf(html_file, tmp_path / "out.pdf", backend="latex")
        assert not outcome.ok
        assert "unknown pdf backend" in outcome.detail

    def test_weasyprint_requested_but_unavailable(
        self, html_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(pdf_mod, "weasyprint_available", lambda: None)
        outcome = export_pdf(html_file, tmp_path / "out.pdf", backend="weasyprint")
        assert not outcome.ok
        assert "trading-cli[pdf]" in outcome.detail

    def test_auto_with_no_backends_fails_cleanly(
        self, html_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(pdf_mod, "weasyprint_available", lambda: None)
        monkeypatch.setattr(pdf_mod, "find_chromium", lambda: None)
        outcome = export_pdf(html_file, tmp_path / "out.pdf", backend="auto")
        assert not outcome.ok
        assert "no usable PDF backend" in outcome.detail

    def test_chromium_success(
        self, html_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        dest = tmp_path / "out.pdf"

        def fake_run(args, **kwargs):
            Path(dest).write_bytes(b"%PDF-1.7\nfake body")
            return subprocess.CompletedProcess(args, 0)

        monkeypatch.setattr(pdf_mod, "weasyprint_available", lambda: None)
        monkeypatch.setattr(pdf_mod, "find_chromium", lambda: "fake-chrome")
        monkeypatch.setattr(pdf_mod.subprocess, "run", fake_run)
        outcome = export_pdf(html_file, dest, backend="chromium")
        assert outcome == PdfOutcome(True, "chromium")
        assert pdf_signature_ok(dest)

    def test_chromium_bad_output_rejected(
        self, html_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        dest = tmp_path / "out.pdf"

        def fake_run(args, **kwargs):
            Path(dest).write_bytes(b"<html>error page</html>")
            return subprocess.CompletedProcess(args, 0)

        monkeypatch.setattr(pdf_mod, "find_chromium", lambda: "fake-chrome")
        monkeypatch.setattr(pdf_mod.subprocess, "run", fake_run)
        outcome = export_pdf(html_file, dest, backend="chromium")
        assert not outcome.ok
        assert "no valid PDF" in outcome.detail

    def test_chromium_timeout(
        self, html_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def fake_run(args, **kwargs):
            raise subprocess.TimeoutExpired(args, kwargs.get("timeout", 1))

        monkeypatch.setattr(pdf_mod, "find_chromium", lambda: "fake-chrome")
        monkeypatch.setattr(pdf_mod.subprocess, "run", fake_run)
        outcome = export_pdf(html_file, tmp_path / "o.pdf", backend="chromium",
                             timeout_s=1.0)
        assert not outcome.ok
        assert "timed out" in outcome.detail

    def test_chromium_launch_failure(
        self, html_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def fake_run(args, **kwargs):
            raise OSError("cannot exec")

        monkeypatch.setattr(pdf_mod, "find_chromium", lambda: "fake-chrome")
        monkeypatch.setattr(pdf_mod.subprocess, "run", fake_run)
        outcome = export_pdf(html_file, tmp_path / "o.pdf", backend="chromium")
        assert not outcome.ok
        assert "failed to launch" in outcome.detail
