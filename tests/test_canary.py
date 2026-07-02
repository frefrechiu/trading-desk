"""doctor --canary: end-to-end provider preflight probes."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from trading_cli.doctor import (
    CheckRow,
    HealthResult,
    canary_check,
    run_canary,
)
from trading_cli.main import cli

ANTIGRAVITY_STDERR = (
    "To continue using Gemini, please migrate to the Antigravity suite of products"
)


class TestCanaryCheck:
    @pytest.mark.parametrize("provider", ["claude", "codex", "gemini"])
    def test_healthy_provider(
        self, provider: str, with_fake_cli, monkeypatch, tmp_path: Path
    ) -> None:
        fixture = tmp_path / "ok.json"
        fixture.write_text(
            json.dumps({"stdout": "OK\n", "stderr": "", "exit_code": 0}),
            encoding="utf-8",
        )
        monkeypatch.setenv("FAKE_CLI_FIXTURE", str(fixture))
        row = canary_check(provider, timeout_s=30)
        assert row.healthy, row.detail
        assert "responded" in row.detail

    def test_eligibility_failure_reported(
        self, with_fake_cli, monkeypatch, tmp_path: Path
    ) -> None:
        fixture = tmp_path / "fail.json"
        fixture.write_text(
            json.dumps({"stdout": "", "stderr": ANTIGRAVITY_STDERR, "exit_code": 1}),
            encoding="utf-8",
        )
        monkeypatch.setenv("FAKE_CLI_FIXTURE", str(fixture))
        row = canary_check("gemini", timeout_s=30)
        assert not row.healthy
        assert row.status == HealthResult.ERROR
        assert "exit 1" in row.detail
        assert "Antigravity" in row.detail

    def test_missing_executable(self, monkeypatch, tmp_path: Path) -> None:
        empty = tmp_path / "empty-bin"
        empty.mkdir()
        monkeypatch.setenv("PATH", str(empty))
        row = canary_check("gemini", timeout_s=5)
        assert row.status == HealthResult.NOT_FOUND

    def test_unknown_cli_name(self) -> None:
        row = canary_check("chatgpt-desktop", timeout_s=5)
        assert row.status == HealthResult.ERROR
        assert "unknown CLI" in row.detail


class TestRunCanary:
    def test_deduplicates_and_sorts_providers(self) -> None:
        seen: list[str] = []

        def fake_check(name: str, timeout_s: float = 60.0) -> CheckRow:
            seen.append(name)
            return CheckRow(name, HealthResult.OK, "stub")

        with patch("trading_cli.doctor.canary_check", side_effect=fake_check):
            rows = run_canary(["gemini", "claude", "gemini", "claude"])
        assert seen == ["claude", "gemini"]
        assert [r.name for r in rows] == ["claude", "gemini"]


class TestDoctorCanaryCommand:
    def _doctor_rows(self):
        return (
            [CheckRow("claude", HealthResult.OK, "/bin/claude")],
            [CheckRow("logs", HealthResult.OK, "writable")],
        )

    def test_canary_all_healthy_exits_zero(self) -> None:
        runner = CliRunner()
        with patch("trading_cli.main.run_doctor", return_value=self._doctor_rows()), \
             patch(
                 "trading_cli.main.run_canary",
                 return_value=[
                     CheckRow("claude", HealthResult.OK, "responded (2 chars)"),
                     CheckRow("codex", HealthResult.OK, "responded (2 chars)"),
                     CheckRow("gemini", HealthResult.OK, "responded (2 chars)"),
                 ],
             ):
            result = runner.invoke(cli, ["doctor", "--canary"])
        assert result.exit_code == 0, result.output
        assert "provider canary" in result.output

    def test_canary_failure_exits_one(self) -> None:
        runner = CliRunner()
        with patch("trading_cli.main.run_doctor", return_value=self._doctor_rows()), \
             patch(
                 "trading_cli.main.run_canary",
                 return_value=[
                     CheckRow("gemini", HealthResult.ERROR,
                              "gemini exit 1: migrate to the Antigravity suite"),
                 ],
             ):
            result = runner.invoke(cli, ["doctor", "--canary"])
        assert result.exit_code == 1
        assert "Antigravity" in result.output

    def test_canaries_only_configured_providers(self) -> None:
        """--config examples/all-claude.json → only claude is canaried."""
        captured: list[list[str]] = []

        def fake_run_canary(names, timeout_s=60.0):
            captured.append(sorted(set(names)))
            return [CheckRow(n, HealthResult.OK, "stub") for n in sorted(set(names))]

        runner = CliRunner()
        with patch("trading_cli.main.run_doctor", return_value=self._doctor_rows()), \
             patch("trading_cli.main.run_canary", side_effect=fake_run_canary):
            result = runner.invoke(
                cli, ["doctor", "--canary", "--config", "examples/all-claude.json"]
            )
        assert result.exit_code == 0, result.output
        assert captured == [["claude"]]

    def test_without_canary_flag_no_probe(self) -> None:
        runner = CliRunner()
        with patch("trading_cli.main.run_doctor", return_value=self._doctor_rows()), \
             patch("trading_cli.main.run_canary") as mock_canary:
            result = runner.invoke(cli, ["doctor"])
        assert result.exit_code == 0
        mock_canary.assert_not_called()
