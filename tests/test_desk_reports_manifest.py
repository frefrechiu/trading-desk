"""TUI discovery of the multi-format layout (manifest-based) + fallbacks."""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from trading_cli.exporters import export_run
from trading_cli.exporters.models import Decision, RunResult, RunStatus
from trading_desk.store.reports import (
    discover_reports,
    latest_run_report,
    meta_for_path,
    parse_report,
    reports_for_ticker,
)


def make_run(
    project: Path,
    ticker: str = "TSM",
    as_of: str = "2026-07-02",
    run_id: str = "20260702T000000-cafe",
    decision_line: str = "FINAL TRADING DECISION: **BUY**",
    formats: set[str] | None = None,
) -> Path:
    """Create a realistic manifest-backed run using the real exporter."""
    result = RunResult(
        run_id=run_id, ticker=ticker, as_of=as_of, status=RunStatus.COMPLETE,
        decision=Decision(rating="BUY", text=decision_line),
    )
    artifacts, _ = export_run(
        report_markdown=f"# Report — {ticker}\n\n{decision_line}\n",
        result=result,
        run_config={},
        model_assignments={},
        validation_issues=[],
        formats=formats or {"md", "html", "json"},
        reports_dir=project / "reports",
        outputs_dir=project / "outputs",
        project_root=project,
        started_at=datetime.now(timezone.utc),
    )
    return artifacts.markdown_path


class TestManifestDiscovery:
    def test_discovers_manifest_run(self, tmp_path: Path) -> None:
        md = make_run(tmp_path)
        metas = discover_reports(tmp_path / "outputs")
        assert len(metas) == 1
        meta = metas[0]
        assert meta.path == md
        assert meta.ticker == "TSM"
        assert meta.run_id == "20260702T000000-cafe"
        assert meta.decision == "BUY"
        assert meta.html_path is not None and meta.html_path.exists()
        assert meta.pdf_path is None
        assert meta.manifest_path is not None

    def test_mixed_legacy_and_manifest(self, tmp_path: Path) -> None:
        out = tmp_path / "outputs"
        out.mkdir()
        legacy = out / "NVDA_2026-06-01.md"
        legacy.write_text("HOLD", encoding="utf-8")
        make_run(tmp_path)
        time.sleep(0.05)
        os.utime(legacy, None)  # legacy touched most recently
        metas = discover_reports(out)
        assert [m.ticker for m in metas] == ["NVDA", "TSM"]
        assert metas[0].run_id is None  # legacy entries carry no run metadata

    def test_invalid_manifest_skipped(self, tmp_path: Path) -> None:
        out = tmp_path / "outputs"
        bad = out / "TSM_2026-07-02_bad"
        bad.mkdir(parents=True)
        (bad / "manifest.json").write_text("{not json", encoding="utf-8")
        wrong_schema = out / "TSM_2026-07-02_wrong"
        wrong_schema.mkdir()
        (wrong_schema / "manifest.json").write_text(
            json.dumps({"run_id": "x"}), encoding="utf-8"
        )
        (out / "no_manifest_dir").mkdir()
        assert discover_reports(out) == []

    def test_manifest_with_missing_markdown_skipped(self, tmp_path: Path) -> None:
        md = make_run(tmp_path)
        md.unlink()
        assert discover_reports(tmp_path / "outputs") == []

    def test_reports_for_ticker_sees_manifest_runs(self, tmp_path: Path) -> None:
        make_run(tmp_path)
        assert len(reports_for_ticker("tsm", tmp_path / "outputs")) == 1
        assert reports_for_ticker("NVDA", tmp_path / "outputs") == []

    def test_unicode_project_dir(self, tmp_path: Path) -> None:
        project = tmp_path / "專案 目錄"
        project.mkdir()
        make_run(project)
        metas = discover_reports(project / "outputs")
        assert len(metas) == 1
        assert metas[0].decision == "BUY"


class TestFilenameParsing:
    def test_new_layout_filename_extracts_run_id(self, tmp_path: Path) -> None:
        p = tmp_path / "TSM_2026-05-06_20260702T101530-ab12.md"
        p.write_text("FINAL TRADING DECISION: **SELL**", encoding="utf-8")
        meta = parse_report(p)
        assert meta is not None
        assert meta.ticker == "TSM"
        assert meta.run_id == "20260702T101530-ab12"
        assert meta.decision == "SELL"

    def test_legacy_filename_has_no_run_id(self, tmp_path: Path) -> None:
        p = tmp_path / "TSM_2026-05-06.md"
        p.write_text("BUY", encoding="utf-8")
        meta = parse_report(p)
        assert meta is not None
        assert meta.run_id is None


class TestLatestRunReport:
    def test_prefers_manifest_over_legacy(self, tmp_path: Path) -> None:
        md = make_run(tmp_path)
        legacy = tmp_path / "outputs" / "TSM_2026-07-02.md"
        legacy.write_text("old layout", encoding="utf-8")
        assert latest_run_report("TSM", "2026-07-02", tmp_path) == md

    def test_reports_dir_fallback_without_manifest(self, tmp_path: Path) -> None:
        rep = tmp_path / "reports"
        rep.mkdir()
        md = rep / "TSM_2026-07-02_20260702T111111-beef.md"
        md.write_text("x", encoding="utf-8")
        assert latest_run_report("TSM", "2026-07-02", tmp_path) == md

    def test_legacy_fallback(self, tmp_path: Path) -> None:
        out = tmp_path / "outputs"
        out.mkdir()
        legacy = out / "TSM_2026-07-02.md"
        legacy.write_text("x", encoding="utf-8")
        assert latest_run_report("TSM", "2026-07-02", tmp_path) == legacy

    def test_lowercase_ticker_normalized(self, tmp_path: Path) -> None:
        md = make_run(tmp_path)
        assert latest_run_report("tsm", "2026-07-02", tmp_path) == md

    def test_none_when_nothing_produced(self, tmp_path: Path) -> None:
        assert latest_run_report("TSM", "2026-07-02", tmp_path) is None


class TestMetaForPath:
    def test_enriches_bare_path_with_manifest_artifacts(self, tmp_path: Path) -> None:
        md = make_run(tmp_path)
        meta = meta_for_path(md, tmp_path / "outputs")
        assert meta is not None
        assert meta.html_path is not None

    def test_falls_back_to_filename_parse(self, tmp_path: Path) -> None:
        p = tmp_path / "NVDA_2026-07-02_20260702T000000-feed.md"
        p.write_text("HOLD", encoding="utf-8")
        meta = meta_for_path(p, tmp_path / "outputs")
        assert meta is not None
        assert meta.ticker == "NVDA"
        assert meta.html_path is None
