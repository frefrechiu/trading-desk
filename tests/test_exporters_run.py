"""export_run orchestration: artifact set, partial exports, JSON validation."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

from trading_cli.exporters import export_run, parse_formats
from trading_cli.exporters.models import (
    Decision,
    ExportState,
    RunManifest,
    RunResult,
    RunStatus,
    extract_rating,
    relativize,
    resolve_artifact,
)
from trading_cli.exporters.pdf import PdfOutcome

REPORT_MD = (
    "# Trading Research Report — TSM (2026-07-02)\n\n"
    "Research only.\n\nFINAL TRADING DECISION: **BUY**\n"
)


def _result(run_id: str = "20260702T000000-cafe") -> RunResult:
    return RunResult(
        run_id=run_id,
        ticker="TSM",
        as_of="2026-07-02",
        status=RunStatus.COMPLETE,
        decision=Decision(rating="BUY", text="BUY — thesis intact for TSM."),
    )


def _export(tmp_path: Path, formats: set[str], **kwargs):
    return export_run(
        report_markdown=REPORT_MD,
        result=_result(),
        run_config={"depth": "quick"},
        model_assignments={"market_analyst": "codex"},
        validation_issues=[],
        formats=formats,
        reports_dir=tmp_path / "reports",
        outputs_dir=tmp_path / "outputs",
        project_root=tmp_path,
        started_at=datetime.now(timezone.utc),
        **kwargs,
    )


class TestParseFormats:
    def test_parses_and_normalizes(self) -> None:
        assert parse_formats("MD, html") == {"md", "html"}

    def test_unknown_format_rejected(self) -> None:
        with pytest.raises(ValueError, match="unknown format"):
            parse_formats("md,docx")

    def test_empty_rejected(self) -> None:
        with pytest.raises(ValueError, match="at least one"):
            parse_formats(" , ")


class TestExportRun:
    def test_full_success_with_pdf(self, tmp_path: Path) -> None:
        def fake_pdf(html_path, dest, backend="auto", timeout_s=120.0):
            Path(dest).write_bytes(b"%PDF-1.7\nx")
            return PdfOutcome(True, "chromium")

        with patch("trading_cli.exporters.export_pdf", side_effect=fake_pdf):
            artifacts, manifest = _export(tmp_path, {"md", "html", "pdf", "json"})

        run_dir = tmp_path / "outputs" / "TSM_2026-07-02_20260702T000000-cafe"
        assert artifacts.markdown_path.read_text(encoding="utf-8") == REPORT_MD
        assert (run_dir / "report.html").exists()
        assert (run_dir / "report.pdf").read_bytes().startswith(b"%PDF-")
        assert (run_dir / "result.json").exists()
        assert manifest.status == RunStatus.COMPLETE
        assert all(
            manifest.export_status[fmt] == ExportState.OK
            for fmt in ("md", "html", "pdf", "json")
        )

    def test_artifact_naming_layout(self, tmp_path: Path) -> None:
        artifacts, _ = _export(tmp_path, {"md", "json"})
        assert artifacts.markdown_path == (
            tmp_path / "reports" / "TSM_2026-07-02_20260702T000000-cafe.md"
        )
        assert artifacts.result_path.parent.name == "TSM_2026-07-02_20260702T000000-cafe"

    def test_written_json_revalidates_with_pydantic(self, tmp_path: Path) -> None:
        artifacts, _ = _export(tmp_path, {"md", "json"})
        result = RunResult.model_validate_json(
            artifacts.result_path.read_text(encoding="utf-8")
        )
        assert result.schema_version == "1.1"
        assert result.ticker == "TSM"
        assert result.as_of == "2026-07-02"
        assert result.decision.rating == "BUY"
        manifest = RunManifest.model_validate_json(
            artifacts.manifest_path.read_text(encoding="utf-8")
        )
        assert manifest.model_assignments == {"market_analyst": "codex"}
        assert manifest.duration_seconds >= 0

    def test_manifest_paths_relative_posix(self, tmp_path: Path) -> None:
        artifacts, manifest = _export(tmp_path, {"md", "html", "json"})
        assert manifest.artifacts.markdown == (
            "reports/TSM_2026-07-02_20260702T000000-cafe.md"
        )
        assert "\\" not in manifest.artifacts.html
        resolved = resolve_artifact(manifest.artifacts.markdown, tmp_path)
        assert resolved == artifacts.markdown_path

    def test_pdf_failure_keeps_md_and_json(self, tmp_path: Path) -> None:
        with patch(
            "trading_cli.exporters.export_pdf",
            return_value=PdfOutcome(False, None, "no usable PDF backend: nope"),
        ):
            artifacts, manifest = _export(tmp_path, {"md", "pdf", "json"})
        assert artifacts.markdown_path.exists()
        assert artifacts.result_path.exists()
        assert artifacts.pdf_path is None
        assert manifest.status == RunStatus.PARTIAL
        assert manifest.export_status["pdf"] == ExportState.FAILED
        assert any("pdf export failed" in w for w in manifest.warnings)
        # result.json records the degraded status + warning too
        result = RunResult.model_validate_json(
            artifacts.result_path.read_text(encoding="utf-8")
        )
        assert result.status == RunStatus.PARTIAL
        assert any("pdf export failed" in w for w in result.warnings)

    def test_html_failure_keeps_md_and_json(self, tmp_path: Path) -> None:
        with patch(
            "trading_cli.exporters.export_html",
            side_effect=RuntimeError("renderer exploded"),
        ):
            artifacts, manifest = _export(tmp_path, {"md", "html", "pdf", "json"})
        assert artifacts.markdown_path.exists()
        assert artifacts.result_path.exists()
        assert manifest.export_status["html"] == ExportState.FAILED
        assert manifest.export_status["pdf"] == ExportState.FAILED
        assert manifest.status == RunStatus.PARTIAL

    def test_md_skippable(self, tmp_path: Path) -> None:
        artifacts, manifest = _export(tmp_path, {"json"})
        assert artifacts.markdown_path is None
        assert manifest.export_status["md"] == ExportState.SKIPPED
        assert manifest.artifacts.markdown is None

    def test_markdown_override_respected(self, tmp_path: Path) -> None:
        custom = tmp_path / "custom" / "my-report.md"
        artifacts, manifest = _export(
            tmp_path, {"md", "json"}, markdown_override=custom
        )
        assert artifacts.markdown_path == custom
        assert custom.read_text(encoding="utf-8") == REPORT_MD
        assert resolve_artifact(manifest.artifacts.markdown, tmp_path) == custom

    def test_failed_run_status_not_upgraded(self, tmp_path: Path) -> None:
        result = _result()
        result.status = RunStatus.FAILED
        _, manifest = export_run(
            report_markdown=REPORT_MD,
            result=result,
            run_config={},
            model_assignments={},
            validation_issues=["empty_output"],
            formats={"md", "json"},
            reports_dir=tmp_path / "reports",
            outputs_dir=tmp_path / "outputs",
            project_root=tmp_path,
            started_at=datetime.now(timezone.utc),
        )
        assert manifest.status == RunStatus.FAILED
        assert manifest.validation_issues == ["empty_output"]


class TestPathHelpers:
    def test_relativize_outside_root_falls_back_to_absolute(
        self, tmp_path: Path
    ) -> None:
        outside = tmp_path / "elsewhere" / "file.md"
        outside.parent.mkdir()
        outside.write_text("x", encoding="utf-8")
        recorded = relativize(outside, tmp_path / "project")
        assert Path(recorded).is_absolute()
        assert resolve_artifact(recorded, tmp_path / "project") == Path(recorded)

    def test_resolve_artifact_none(self, tmp_path: Path) -> None:
        assert resolve_artifact(None, tmp_path) is None


class TestExtractRating:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("**Rating**: Overweight\nthesis...", "OVERWEIGHT"),
            ("FINAL TRADING DECISION: **BUY**", "BUY"),
            ("all said, HOLD for now", "HOLD"),
            ("nothing conclusive here", None),
            ("", None),
        ],
    )
    def test_variants(self, text: str, expected: str | None) -> None:
        assert extract_rating(text) == expected
