"""Failed runs must produce informative reports, never metadata-only ones.

Reproduces the MU incident (gemini Antigravity eligibility error aborting the
graph before any agent completed) and pins the graceful-failure behaviour:
'## Run Failure' section in md AND html, populated agent statuses, preflight
fail-fast, and explicit-fallback remapping.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from trading_cli.doctor import CheckRow, HealthResult
from trading_cli.exporters.html import render_html
from trading_cli.exporters.models import RunManifest, RunResult
from trading_cli.main import RunError, _derive_failed_agent_statuses, cli

GEMINI_ERROR = (
    "graph run failed: CliIneligibleError: gemini exit 1: Code Assist for "
    "individuals. To continue using Gemini, please migrate to the Antigravity "
    "suite of products: https://antigravity.google"
)


def _provider_error() -> RunError:
    return RunError(
        message=GEMINI_ERROR,
        cli="gemini",
        agent_label="news_analyst",
        kind="provider_error",
    )


def _healthy_canary(names, timeout_s=60.0):
    return [CheckRow(n, HealthResult.OK, "responded (stub)") for n in sorted(set(names))]


def _gemini_down_canary(names, timeout_s=60.0):
    rows = []
    for n in sorted(set(names)):
        if n == "gemini":
            rows.append(CheckRow(
                "gemini", HealthResult.ERROR,
                "gemini exit 1: please migrate to the Antigravity suite",
            ))
        else:
            rows.append(CheckRow(n, HealthResult.OK, "responded (stub)"))
    return rows


def _codex_down_canary(names, timeout_s=60.0):
    rows = []
    for n in sorted(set(names)):
        if n == "codex":
            rows.append(CheckRow(
                "codex", HealthResult.ERROR, "codex exit 1: not signed in",
            ))
        else:
            rows.append(CheckRow(n, HealthResult.OK, "responded (stub)"))
    return rows


def _all_down_canary(names, timeout_s=60.0):
    return [
        CheckRow(n, HealthResult.ERROR, f"{n} exit 1: dead")
        for n in sorted(set(names))
    ]


@pytest.fixture
def workdir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _read_result(workdir: Path) -> RunResult:
    files = list((workdir / "outputs").glob("*/result.json"))
    assert len(files) == 1
    return RunResult.model_validate_json(files[0].read_text(encoding="utf-8"))


def _read_manifest(workdir: Path) -> RunManifest:
    files = list((workdir / "outputs").glob("*/manifest.json"))
    assert len(files) == 1
    return RunManifest.model_validate_json(files[0].read_text(encoding="utf-8"))


class TestRendererNotGuilty:
    def test_html_renders_large_markdown_fully(self) -> None:
        """Phase 1 proof: the HTML exporter reproduces every section of a
        non-empty report — the empty MU html mirrored empty markdown."""
        sections = [
            f"## Section {i}\n\n" + (f"paragraph {i} content. " * 200)
            for i in range(8)
        ]
        markdown = "# Big Report\n\n" + "\n\n".join(sections)
        assert len(markdown) > 20_000  # comparable to a healthy report
        html = render_html(markdown, "big")
        for i in range(8):
            assert f"<h2>Section {i}</h2>" in html
        assert len(html) > len(markdown)


class TestFailedReportContent:
    def _run_failed(self, extra_args: list[str] | None = None):
        runner = CliRunner()
        with patch(
            "trading_cli.main._run_graph", return_value=(None, _provider_error())
        ), patch("trading_cli.main.run_canary", side_effect=_healthy_canary):
            return runner.invoke(
                cli, ["analyze", "MU", "--date", "2026-07-02", *(extra_args or [])]
            )

    def test_markdown_contains_failure_section(self, workdir: Path) -> None:
        result = self._run_failed()
        assert result.exit_code == 2
        md_files = list((workdir / "reports").glob("MU_*.md"))
        assert len(md_files) == 1
        body = md_files[0].read_text(encoding="utf-8")
        assert "## Run Failure" in body
        assert "`gemini`" in body
        assert "`news_analyst`" in body
        assert "Antigravity" in body
        assert "trading-cli doctor --canary" in body
        assert "--fallback-cli" in body

    def test_html_shows_same_failure_section(self, workdir: Path) -> None:
        result = self._run_failed()
        assert result.exit_code == 2
        html_files = list((workdir / "outputs").glob("*/report.html"))
        assert len(html_files) == 1
        html = html_files[0].read_text(encoding="utf-8")
        assert "Run Failure" in html
        assert "Antigravity" in html
        assert "doctor --canary" in html

    def test_agent_statuses_populated(self, workdir: Path) -> None:
        result = self._run_failed()
        assert result.exit_code == 2
        parsed = _read_result(workdir)
        assert parsed.status.value == "failed"
        assert parsed.agents, "agent_statuses must not be empty on failure"
        by_name = {a.name: a for a in parsed.agents}
        assert by_name["news_analyst"].status == "failed"
        # cli reflects the *configured* mapping (codex by default), not the
        # injected historical gemini error simulated by _provider_error().
        assert by_name["news_analyst"].cli == "codex"
        assert all(a.status in ("failed", "skipped", "completed") for a in parsed.agents)
        manifest = _read_manifest(workdir)
        assert manifest.agent_statuses
        assert manifest.status.value == "failed"

    def test_legacy_output_gets_failure_section_too(self, workdir: Path) -> None:
        out = workdir / "legacy.md"
        result = self._run_failed(["--output", str(out)])
        assert result.exit_code == 2
        body = out.read_text(encoding="utf-8")
        assert "## Run Failure" in body
        assert not (workdir / "outputs").exists()  # legacy contract intact


class TestPreflight:
    def test_failure_without_fallback_skips_graph(self, workdir: Path) -> None:
        graph = MagicMock()
        runner = CliRunner()
        with patch("trading_cli.main._run_graph", graph), \
             patch("trading_cli.main.run_canary", side_effect=_codex_down_canary):
            result = runner.invoke(
                cli, ["analyze", "MU", "--date", "2026-07-02",
                      "--strict-providers"])
        assert result.exit_code == 2
        graph.assert_not_called()
        assert "--fallback-cli" in result.output  # actionable message
        md = list((workdir / "reports").glob("MU_*.md"))[0].read_text(encoding="utf-8")
        assert "## Run Failure" in md
        parsed = _read_result(workdir)
        by_name = {a.name: a for a in parsed.agents}
        # codex-mapped agents failed, everything else skipped (nothing ran)
        assert by_name["news_analyst"].status == "failed"
        assert by_name["portfolio_manager"].status == "skipped"

    def test_explicit_fallback_remaps_and_completes(self, workdir: Path) -> None:
        def graph_ok(config, ticker, trade_date, progress, ctx):
            mapping = config["agent_cli_mapping"]
            assert "codex" not in set(mapping.values()), "fallback not applied"
            # Regression (observed live): the pre-graph memory reflection uses
            # quick_think_cli (default codex) — it must be remapped too, or
            # the run dies before the first agent despite the agent remap.
            assert config["quick_think_cli"] != "codex"
            from trading_cli.reporting import AgentSection

            ctx.add(AgentSection(title="Fundamentals", cli=mapping["fundamentals_analyst"],
                                 content=f"{ticker} data."))
            return (
                {"final_trade_decision": f"HOLD — balanced view on {ticker}."},
                None,
            )

        runner = CliRunner()
        with patch("trading_cli.main._run_graph", graph_ok), \
             patch("trading_cli.main.run_canary", side_effect=_codex_down_canary):
            result = runner.invoke(
                cli, ["analyze", "MU", "--date", "2026-07-02",
                      "--fallback-cli", "claude"]
            )
        assert result.exit_code == 0, result.output
        assert "FALLBACK" in result.output  # loud, never silent
        parsed = _read_result(workdir)
        assert parsed.status.value == "complete"
        assert parsed.requested_providers["market_analyst"] == "codex"
        assert parsed.effective_providers["market_analyst"] == "claude"
        assert any("provider fallback applied" in w for w in parsed.warnings)
        manifest = _read_manifest(workdir)
        assert manifest.requested_model_assignments["market_analyst"] == "codex"
        assert manifest.model_assignments["market_analyst"] == "claude"

    def test_fallback_provider_itself_unhealthy_fails_fast(self, workdir: Path) -> None:
        def all_down(names, timeout_s=60.0):
            return [
                CheckRow(n, HealthResult.ERROR, f"{n} exit 1: not eligible")
                for n in sorted(set(names))
            ]

        graph = MagicMock()
        runner = CliRunner()
        with patch("trading_cli.main._run_graph", graph), \
             patch("trading_cli.main.run_canary", side_effect=all_down):
            result = runner.invoke(
                cli, ["analyze", "MU", "--date", "2026-07-02",
                      "--fallback-cli", "claude"]
            )
        assert result.exit_code == 2
        graph.assert_not_called()

    def test_all_claude_config_canaries_only_claude(self, workdir: Path) -> None:
        captured: list[list[str]] = []

        def capture(names, timeout_s=60.0):
            captured.append(sorted(set(names)))
            return _healthy_canary(names)

        def graph_ok(config, ticker, trade_date, progress, ctx):
            return ({"final_trade_decision": f"HOLD — steady on {ticker}."}, None)

        config = workdir / "all-claude.json"
        mapping = {
            agent: "claude" for agent in (
                "fundamentals_analyst", "market_analyst", "news_analyst",
                "social_media_analyst", "bull_researcher", "bear_researcher",
                "research_manager", "trader", "aggressive_debator",
                "conservative_debator", "neutral_debator", "portfolio_manager",
            )
        }
        config.write_text(
            json.dumps({
                "agent_cli_mapping": mapping,
                # Out-of-node providers count too (memory reflection).
                "quick_think_cli": "claude",
                "deep_think_cli": "claude",
            }),
            encoding="utf-8",
        )

        runner = CliRunner()
        with patch("trading_cli.main._run_graph", graph_ok), \
             patch("trading_cli.main.run_canary", side_effect=capture):
            result = runner.invoke(
                cli, ["analyze", "MU", "--date", "2026-07-02",
                      "--config", str(config)]
            )
        assert result.exit_code == 0, result.output
        assert captured == [["claude"]]

    def test_config_key_fallback_applies(self, workdir: Path) -> None:
        """Persistent "fallback_cli" config key works like the CLI flag."""
        config = workdir / "with-fallback.json"
        config.write_text(json.dumps({"fallback_cli": "claude"}), encoding="utf-8")

        def graph_ok(config_dict, ticker, trade_date, progress, ctx):
            assert "codex" not in set(config_dict["agent_cli_mapping"].values())
            return ({"final_trade_decision": f"HOLD — balanced view on {ticker}."}, None)

        runner = CliRunner()
        with patch("trading_cli.main._run_graph", graph_ok), \
             patch("trading_cli.main.run_canary", side_effect=_codex_down_canary):
            result = runner.invoke(
                cli, ["analyze", "MU", "--date", "2026-07-02",
                      "--config", str(config)]
            )
        assert result.exit_code == 0, result.output
        parsed = _read_result(workdir)
        assert parsed.effective_providers["news_analyst"] == "claude"

    def test_cli_flag_overrides_config_key(self, workdir: Path) -> None:
        config = workdir / "with-fallback.json"
        config.write_text(json.dumps({"fallback_cli": "codex"}), encoding="utf-8")
        remapped_to: list[str] = []

        def graph_ok(config_dict, ticker, trade_date, progress, ctx):
            remapped_to.append(config_dict["agent_cli_mapping"]["news_analyst"])
            return ({"final_trade_decision": f"HOLD — balanced view on {ticker}."}, None)

        runner = CliRunner()
        with patch("trading_cli.main._run_graph", graph_ok), \
             patch("trading_cli.main.run_canary", side_effect=_codex_down_canary):
            result = runner.invoke(
                cli, ["analyze", "MU", "--date", "2026-07-02",
                      "--config", str(config), "--fallback-cli", "claude"]
            )
        assert result.exit_code == 0, result.output
        assert remapped_to == ["claude"]  # flag beat the config key

    def test_invalid_config_fallback_rejected(self, workdir: Path) -> None:
        config = workdir / "bad-fallback.json"
        config.write_text(json.dumps({"fallback_cli": "gpt4all"}), encoding="utf-8")
        runner = CliRunner()
        with patch("trading_cli.main._run_graph", MagicMock()) as graph, \
             patch("trading_cli.main.run_canary", side_effect=_healthy_canary):
            result = runner.invoke(
                cli, ["analyze", "MU", "--date", "2026-07-02",
                      "--config", str(config)]
            )
        assert result.exit_code == 2
        assert "fallback_cli" in result.output
        graph.assert_not_called()

    def test_no_preflight_skips_canary(self, workdir: Path) -> None:
        def graph_ok(config, ticker, trade_date, progress, ctx):
            return ({"final_trade_decision": f"HOLD — fine for {ticker}."}, None)

        canary = MagicMock()
        runner = CliRunner()
        with patch("trading_cli.main._run_graph", graph_ok), \
             patch("trading_cli.main.run_canary", canary):
            result = runner.invoke(
                cli, ["analyze", "MU", "--date", "2026-07-02", "--no-preflight"]
            )
        assert result.exit_code == 0, result.output
        canary.assert_not_called()


class TestAgentStatusDerivation:
    def test_jsonl_outcomes_drive_statuses(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        log = tmp_path / "cli_calls.123.jsonl"
        records = [
            {"agent": "market_analyst", "status": "ok"},
            {"agent": "fundamentals_analyst", "status": "ok"},
            {"agent": "news_analyst", "status": "ineligible"},
        ]
        log.write_text(
            "\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8"
        )
        monkeypatch.setattr(
            "tradingagents_cli.llm.cli_llm.get_logger",
            lambda *a, **kw: SimpleNamespace(path=log),
        )
        mapping = {
            "market_analyst": "codex",
            "fundamentals_analyst": "claude",
            "news_analyst": "gemini",
            "portfolio_manager": "claude",
        }
        statuses = _derive_failed_agent_statuses(mapping, _provider_error())
        by_name = {a.name: a for a in statuses}
        assert by_name["market_analyst"].status == "completed"
        assert by_name["fundamentals_analyst"].status == "completed"
        assert by_name["news_analyst"].status == "failed"
        assert by_name["portfolio_manager"].status == "skipped"

    def test_preflight_kind_marks_provider_agents_failed(self) -> None:
        err = RunError(message="preflight failed", cli="gemini", kind="preflight")
        mapping = {"news_analyst": "gemini", "trader": "claude"}
        statuses = _derive_failed_agent_statuses(mapping, err)
        by_name = {a.name: a for a in statuses}
        assert by_name["news_analyst"].status == "failed"
        assert by_name["trader"].status == "skipped"


class TestTuiFailedRunDiscovery:
    def test_failed_run_visible_with_status(self, tmp_path: Path) -> None:
        from trading_cli.exporters import export_run
        from trading_cli.exporters.models import Decision, RunStatus
        from trading_desk.store.reports import discover_reports

        result = RunResult(
            run_id="20260702T082926-58c8", ticker="MU", as_of="2026-07-02",
            status=RunStatus.FAILED, decision=Decision(rating=None, text=""),
        )
        export_run(
            report_markdown="# Report — MU\n\n## Run Failure\n\nprovider down.\n",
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
        metas = discover_reports(tmp_path / "outputs")
        assert len(metas) == 1
        assert metas[0].status == "failed"
        assert metas[0].decision is None


class TestAutoFallback:
    """Spec §4.1: a dead provider auto-remaps to the first healthy CLI."""

    def _graph_ok_no_codex(self, config, ticker, trade_date, progress, ctx):
        mapping = config["agent_cli_mapping"]
        assert "codex" not in set(mapping.values()), "auto-fallback not applied"
        assert config["quick_think_cli"] != "codex"
        from trading_cli.reporting import AgentSection

        ctx.add(AgentSection(title="Fundamentals", cli=mapping["fundamentals_analyst"],
                             content=f"{ticker} data."))
        return ({"final_trade_decision": f"HOLD — balanced view on {ticker}."}, None)

    def test_auto_remap_when_provider_dead(self, workdir: Path) -> None:
        runner = CliRunner()
        with patch("trading_cli.main._run_graph", self._graph_ok_no_codex), \
             patch("trading_cli.main.run_canary", side_effect=_codex_down_canary):
            result = runner.invoke(cli, ["analyze", "MU", "--date", "2026-07-02"])
        assert result.exit_code == 0, result.output
        assert "FALLBACK" in result.output
        parsed = _read_result(workdir)
        assert parsed.status.value == "complete"
        assert parsed.requested_providers["market_analyst"] == "codex"
        assert parsed.effective_providers["market_analyst"] == "claude"
        assert any("provider fallback applied (auto-selected)" in w
                   for w in parsed.warnings)
        manifest = _read_manifest(workdir)
        assert "empty_output" not in manifest.validation_issues

    def test_auto_remap_with_gemini_config_regression(self, workdir: Path) -> None:
        """The observed 2026-07-02 failure: gemini-bearing config, no flag."""
        mapping = {
            "fundamentals_analyst": "claude", "market_analyst": "codex",
            "news_analyst": "gemini", "social_media_analyst": "gemini",
            "bull_researcher": "claude", "bear_researcher": "gemini",
            "research_manager": "claude", "trader": "claude",
            "aggressive_debator": "gemini", "conservative_debator": "claude",
            "neutral_debator": "codex", "portfolio_manager": "claude",
        }
        cfg = workdir / "config.json"
        cfg.write_text(json.dumps(
            {"agent_cli_mapping": mapping, "quick_think_cli": "gemini"}
        ), encoding="utf-8")

        def graph_ok(config, ticker, trade_date, progress, ctx):
            assert "gemini" not in set(config["agent_cli_mapping"].values())
            assert config["quick_think_cli"] != "gemini"
            from trading_cli.reporting import AgentSection
            ctx.add(AgentSection(title="Fundamentals", cli="claude",
                                 content=f"{ticker} data."))
            return ({"final_trade_decision": f"BUY — strong case on {ticker}."}, None)

        runner = CliRunner()
        with patch("trading_cli.main._run_graph", graph_ok), \
             patch("trading_cli.main.run_canary", side_effect=_gemini_down_canary):
            result = runner.invoke(
                cli, ["analyze", "MU", "--date", "2026-07-02",
                      "--config", str(cfg)])
        assert result.exit_code == 0, result.output
        parsed = _read_result(workdir)
        assert parsed.effective_providers["news_analyst"] == "claude"
        manifest = _read_manifest(workdir)
        assert "empty_output" not in manifest.validation_issues

    def test_all_providers_dead_fails_fast(self, workdir: Path) -> None:
        graph = MagicMock()
        runner = CliRunner()
        with patch("trading_cli.main._run_graph", graph), \
             patch("trading_cli.main.run_canary", side_effect=_all_down_canary):
            result = runner.invoke(cli, ["analyze", "MU", "--date", "2026-07-02"])
        assert result.exit_code == 2
        graph.assert_not_called()
        assert "doctor --canary" in result.output

    def test_strict_providers_fails_fast(self, workdir: Path) -> None:
        graph = MagicMock()
        runner = CliRunner()
        with patch("trading_cli.main._run_graph", graph), \
             patch("trading_cli.main.run_canary", side_effect=_codex_down_canary):
            result = runner.invoke(
                cli, ["analyze", "MU", "--date", "2026-07-02",
                      "--strict-providers"])
        assert result.exit_code == 2
        graph.assert_not_called()
        assert "--fallback-cli" in result.output

    def test_explicit_fallback_beats_auto_selection(self, workdir: Path) -> None:
        # claude down: auto would pick codex (next in preference order);
        # the explicit flag must win instead.
        def claude_down(names, timeout_s=60.0):
            rows = []
            for n in sorted(set(names)):
                if n == "claude":
                    rows.append(CheckRow("claude", HealthResult.ERROR,
                                         "claude exit 1: dead"))
                else:
                    rows.append(CheckRow(n, HealthResult.OK, "responded (stub)"))
            return rows

        def graph_ok(config, ticker, trade_date, progress, ctx):
            from trading_cli.reporting import AgentSection
            ctx.add(AgentSection(title="Fundamentals",
                                 cli=config["agent_cli_mapping"]["fundamentals_analyst"],
                                 content=f"{ticker} data."))
            return ({"final_trade_decision": f"HOLD — {ticker}."}, None)

        runner = CliRunner()
        with patch("trading_cli.main._run_graph", graph_ok), \
             patch("trading_cli.main.run_canary", side_effect=claude_down):
            result = runner.invoke(
                cli, ["analyze", "MU", "--date", "2026-07-02",
                      "--fallback-cli", "gemini"])
        assert result.exit_code == 0, result.output
        parsed = _read_result(workdir)
        assert parsed.effective_providers["fundamentals_analyst"] == "gemini"
        assert not any("(auto-selected)" in w for w in parsed.warnings)
