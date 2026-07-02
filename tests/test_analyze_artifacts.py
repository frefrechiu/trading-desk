"""`trading-cli analyze` multi-format artifact pipeline (fake graph)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from trading_cli.exporters.models import ExportState, RunManifest, RunResult
from trading_cli.exporters.pdf import PdfOutcome
from trading_cli.main import cli


def _fake_run_graph(config, ticker, trade_date, progress, ctx):
    from trading_cli.reporting import AgentSection

    ctx.add(AgentSection(title="Fundamentals", cli="claude",
                         content=f"{ticker} strong revenue."))
    ctx.add(AgentSection(title="Market analysis", cli="codex", content=""))
    return (
        {
            "final_trade_decision": f"**Rating**: Hold\n\nHOLD — balanced view on {ticker}.",
            "fundamentals_report": f"{ticker} strong revenue.",
            "trader_investment_plan": "stand pat",
        },
        None,
    )


@pytest.fixture
def workdir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _healthy_canary(names, timeout_s=60.0):
    """Preflight stub: every provider passes without a real model call."""
    from trading_cli.doctor import CheckRow, HealthResult

    return [CheckRow(n, HealthResult.OK, "responded (stub)") for n in sorted(set(names))]


def _invoke(args: list[str]):
    runner = CliRunner()
    with patch("trading_cli.main._run_graph", _fake_run_graph), \
         patch("trading_cli.main.run_canary", side_effect=_healthy_canary):
        return runner.invoke(cli, ["analyze", *args])


def _read_manifest(workdir: Path) -> RunManifest:
    manifests = list((workdir / "outputs").glob("*/manifest.json"))
    assert len(manifests) == 1
    return RunManifest.model_validate_json(manifests[0].read_text(encoding="utf-8"))


class TestDefaultLayout:
    def test_creates_reports_and_outputs_layout(self, workdir: Path) -> None:
        result = _invoke(["NVDA", "--date", "2026-07-02", "--depth", "quick"])
        assert result.exit_code == 0, result.output

        md_files = list((workdir / "reports").glob("NVDA_2026-07-02_*.md"))
        assert len(md_files) == 1
        body = md_files[0].read_text(encoding="utf-8")
        from trading_cli.disclaimer import DISCLAIMER_TEXT
        assert body.count(DISCLAIMER_TEXT) == 2  # top and bottom

        run_dirs = list((workdir / "outputs").glob("NVDA_2026-07-02_*"))
        assert len(run_dirs) == 1
        assert (run_dirs[0] / "report.html").exists()
        assert (run_dirs[0] / "result.json").exists()
        assert (run_dirs[0] / "manifest.json").exists()
        assert (run_dirs[0] / "report.pdf").exists()  # pdf ships by default

    def test_result_json_contents(self, workdir: Path) -> None:
        result = _invoke(["NVDA", "--date", "2026-07-02"])
        assert result.exit_code == 0, result.output
        result_files = list((workdir / "outputs").glob("*/result.json"))
        parsed = RunResult.model_validate_json(
            result_files[0].read_text(encoding="utf-8")
        )
        assert parsed.schema_version == "1.1"
        assert parsed.ticker == "NVDA"
        assert parsed.as_of == "2026-07-02"
        assert parsed.status.value == "complete"
        assert parsed.decision.rating == "HOLD"
        assert parsed.sources, "per-agent CLI provenance expected"
        statuses = {a.name: a.status for a in parsed.agents}
        assert statuses["Fundamentals"] == "ok"
        assert statuses["Market analysis"] == "empty"

    def test_manifest_contents(self, workdir: Path) -> None:
        result = _invoke(["NVDA", "--date", "2026-07-02", "--depth", "quick"])
        assert result.exit_code == 0, result.output
        manifest = _read_manifest(workdir)
        assert manifest.config["depth"] == "quick"
        assert manifest.model_assignments["portfolio_manager"] == "claude"
        assert manifest.artifacts.markdown.startswith("reports/")
        assert manifest.export_status["md"].value == "ok"
        assert manifest.validation_issues == []
        assert "trading-cli" in manifest.provenance["generator"]

    def test_rerun_never_overwrites(self, workdir: Path) -> None:
        assert _invoke(["NVDA", "--date", "2026-07-02"]).exit_code == 0
        assert _invoke(["NVDA", "--date", "2026-07-02"]).exit_code == 0
        assert len(list((workdir / "reports").glob("NVDA_2026-07-02_*.md"))) == 2
        assert len(list((workdir / "outputs").glob("NVDA_2026-07-02_*"))) == 2


class TestLegacyOutput:
    def test_output_alone_writes_only_markdown(self, workdir: Path) -> None:
        out = workdir / "custom" / "report.md"
        out.parent.mkdir()
        result = _invoke(["TSM", "--date", "2026-07-02", "--output", str(out)])
        assert result.exit_code == 0, result.output
        assert out.exists()
        # Pre-multi-format behaviour: no new-layout directories are created.
        assert not (workdir / "reports").exists()
        assert not (workdir / "outputs").exists()

    def test_output_plus_formats_uses_pipeline(self, workdir: Path) -> None:
        out = workdir / "my.md"
        result = _invoke(
            ["TSM", "--date", "2026-07-02", "--output", str(out),
             "--formats", "md,json"]
        )
        assert result.exit_code == 0, result.output
        assert out.exists()
        manifest = _read_manifest(workdir)
        # Manifest points at the custom markdown path.
        resolved = Path(manifest.artifacts.markdown)
        if not resolved.is_absolute():
            resolved = workdir / resolved
        assert resolved == out


class TestOptions:
    def test_bad_formats_rejected(self, workdir: Path) -> None:
        result = _invoke(["TSM", "--date", "2026-07-02", "--formats", "md,docx"])
        assert result.exit_code != 0
        assert "unknown format" in result.output

    def test_custom_dirs(self, workdir: Path) -> None:
        result = _invoke(
            ["TSM", "--date", "2026-07-02",
             "--reports-dir", "my-reports", "--outputs-dir", "my-outputs",
             "--formats", "md,json"]
        )
        assert result.exit_code == 0, result.output
        assert list((workdir / "my-reports").glob("TSM_*.md"))
        assert list((workdir / "my-outputs").glob("TSM_*/manifest.json"))

    def test_unicode_dirs_and_exchange_ticker(self, workdir: Path) -> None:
        result = _invoke(
            ["2330.TW", "--date", "2026-07-02",
             "--reports-dir", "報告", "--outputs-dir", "輸出"]
        )
        assert result.exit_code == 0, result.output
        md_files = list((workdir / "報告").glob("2330.TW_2026-07-02_*.md"))
        assert len(md_files) == 1
        html_files = list((workdir / "輸出").glob("*/report.html"))
        assert "僅供研究參考" in html_files[0].read_text(encoding="utf-8")


class TestPdfBehaviour:
    def test_pdf_success_writes_valid_signature(self, workdir: Path) -> None:
        def fake_pdf(html_path, dest, backend="auto", timeout_s=120.0):
            Path(dest).write_bytes(b"%PDF-1.7\nbody")
            return PdfOutcome(True, "chromium")

        runner = CliRunner()
        with patch("trading_cli.main._run_graph", _fake_run_graph), \
             patch("trading_cli.main.run_canary", side_effect=_healthy_canary), \
             patch("trading_cli.exporters.export_pdf", side_effect=fake_pdf):
            result = runner.invoke(
                cli, ["analyze", "NVDA", "--date", "2026-07-02",
                      "--formats", "md,json,pdf"]
            )
        assert result.exit_code == 0, result.output
        pdfs = list((workdir / "outputs").glob("*/report.pdf"))
        assert len(pdfs) == 1
        assert pdfs[0].read_bytes().startswith(b"%PDF-")

    def test_pdf_backend_unavailable_partial_success(self, workdir: Path) -> None:
        runner = CliRunner()
        with patch("trading_cli.main._run_graph", _fake_run_graph), \
             patch("trading_cli.main.run_canary", side_effect=_healthy_canary), \
             patch(
                 "trading_cli.exporters.export_pdf",
                 return_value=PdfOutcome(False, None, "no usable PDF backend"),
             ):
            result = runner.invoke(
                cli, ["analyze", "NVDA", "--date", "2026-07-02",
                      "--formats", "md,json,pdf"]
            )
        assert result.exit_code == 1  # partial success
        # Markdown and JSON are retained.
        assert list((workdir / "reports").glob("*.md"))
        result_files = list((workdir / "outputs").glob("*/result.json"))
        parsed = RunResult.model_validate_json(
            result_files[0].read_text(encoding="utf-8")
        )
        assert parsed.status.value == "partial"
        manifest = _read_manifest(workdir)
        assert manifest.export_status["pdf"].value == "failed"


class TestPdfBackendAbsence:
    """Backend ABSENT (no weasyprint, no Chrome/Edge/Chromium) must not fail
    a default-formats run: skipped, no warnings entry, exit 0 (spec final
    review). A present-but-failing backend must still fail the run."""

    def test_no_backend_skips_pdf_and_stays_complete(self, workdir: Path) -> None:
        runner = CliRunner()
        with patch("trading_cli.main._run_graph", _fake_run_graph), \
             patch("trading_cli.main.run_canary", side_effect=_healthy_canary), \
             patch("trading_cli.exporters.weasyprint_available", return_value=None), \
             patch("trading_cli.exporters.find_chromium", return_value=None):
            result = runner.invoke(
                cli, ["analyze", "NVDA", "--date", "2026-07-02"]
            )
        assert result.exit_code == 0, result.output

        manifest = _read_manifest(workdir)
        assert manifest.status.value == "complete"
        assert manifest.export_status["pdf"] == ExportState.SKIPPED
        assert not any("pdf" in w for w in manifest.warnings)

        run_dirs = list((workdir / "outputs").glob("NVDA_2026-07-02_*"))
        assert len(run_dirs) == 1
        assert not (run_dirs[0] / "report.pdf").exists()
        assert (run_dirs[0] / "report.html").exists()
        assert (run_dirs[0] / "result.json").exists()
        md_files = list((workdir / "reports").glob("NVDA_2026-07-02_*.md"))
        assert len(md_files) == 1

        assert "pdf skipped" in result.output

    def test_backend_present_but_failing_still_fails_run(self, workdir: Path) -> None:
        runner = CliRunner()
        with patch("trading_cli.main._run_graph", _fake_run_graph), \
             patch("trading_cli.main.run_canary", side_effect=_healthy_canary), \
             patch(
                 "trading_cli.exporters.export_pdf",
                 return_value=PdfOutcome(False, "chromium", "boom"),
             ):
            result = runner.invoke(
                cli, ["analyze", "NVDA", "--date", "2026-07-02"]
            )
        assert result.exit_code == 1

        manifest = _read_manifest(workdir)
        assert manifest.export_status["pdf"] == ExportState.FAILED
        assert any("pdf export failed" in w for w in manifest.warnings)


class TestValidationDegradation:
    def test_validation_issue_reports_partial(self, workdir: Path) -> None:
        def graph_missing_ticker(config, ticker, trade_date, progress, ctx):
            return ({"final_trade_decision": "HOLD — no instrument mentioned."}, None)

        runner = CliRunner()
        with patch("trading_cli.main._run_graph", graph_missing_ticker), \
             patch("trading_cli.main.run_canary", side_effect=_healthy_canary):
            result = runner.invoke(cli, ["analyze", "NVDA", "--date", "2026-07-02"])
        assert result.exit_code == 1
        manifest = _read_manifest(workdir)
        assert "ticker_not_mentioned" in manifest.validation_issues
        assert manifest.status.value == "partial"


class TestDoctorPdfRows:
    def test_doctor_reports_optional_pdf_backends(self) -> None:
        from unittest.mock import patch as upatch

        from trading_cli.doctor import CheckRow, HealthResult

        runner = CliRunner()
        with upatch("trading_cli.main.run_doctor") as mock_run:
            mock_run.return_value = (
                [CheckRow("claude", HealthResult.OK, "/path/claude")],
                [CheckRow("logs", HealthResult.OK, "writable")],
            )
            result = runner.invoke(cli, ["doctor"])
        assert result.exit_code == 0  # missing PDF backends never fail doctor
        assert "weasyprint" in result.output
        assert "chromium" in result.output
