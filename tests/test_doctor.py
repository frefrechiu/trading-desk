"""Tests for the doctor health checks."""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from trading_cli.doctor import (
    CheckRow,
    HealthResult,
    check_writable_dir,
    doctor_exit_code,
    health_check,
    run_doctor,
)


class TestHealthCheck:
    def test_missing_binary(self) -> None:
        with patch("trading_cli.doctor.shutil.which", return_value=None):
            row = health_check("nonexistent")
        assert row.status == HealthResult.NOT_FOUND
        assert "not on PATH" in row.detail

    def test_ok_exit_zero(self) -> None:
        completed = MagicMock(returncode=0)
        with patch("trading_cli.doctor.shutil.which", return_value="C:/x.cmd"), \
             patch("trading_cli.doctor.subprocess.run", return_value=completed):
            row = health_check("x")
        assert row.status == HealthResult.OK
        assert row.healthy

    def test_ok_exit_one(self) -> None:
        # Some CLIs (e.g. some `--help` paths) return exit 1.
        completed = MagicMock(returncode=1)
        with patch("trading_cli.doctor.shutil.which", return_value="C:/x.cmd"), \
             patch("trading_cli.doctor.subprocess.run", return_value=completed):
            row = health_check("x")
        assert row.status == HealthResult.OK

    def test_error_other_exit(self) -> None:
        completed = MagicMock(returncode=2)
        with patch("trading_cli.doctor.shutil.which", return_value="C:/x.cmd"), \
             patch("trading_cli.doctor.subprocess.run", return_value=completed):
            row = health_check("x")
        assert row.status == HealthResult.ERROR
        assert "exit 2" in row.detail

    def test_timeout(self) -> None:
        with patch("trading_cli.doctor.shutil.which", return_value="C:/x.cmd"), \
             patch("trading_cli.doctor.subprocess.run",
                   side_effect=subprocess.TimeoutExpired(cmd="x", timeout=5)):
            row = health_check("x", timeout_s=5)
        assert row.status == HealthResult.TIMEOUT


class TestWritableDir:
    def test_creates_and_writes(self, tmp_path: Path) -> None:
        target = tmp_path / "new" / "dir"
        row = check_writable_dir(target)
        assert row.healthy
        assert target.is_dir()

    def test_existing_dir_ok(self, tmp_path: Path) -> None:
        row = check_writable_dir(tmp_path)
        assert row.healthy


class TestRunDoctor:
    def test_aggregates_cli_and_dir_rows(self, tmp_path: Path) -> None:
        with patch("trading_cli.doctor.health_check") as hc:
            hc.return_value = CheckRow("claude", HealthResult.OK, "/path")
            cli_rows, dir_rows = run_doctor(
                cli_names=["claude"], log_dir=tmp_path / "logs",
                output_dir=tmp_path / "out",
            )
        assert len(cli_rows) == 1
        assert len(dir_rows) == 2
        assert all(r.healthy for r in dir_rows)


class TestExitCode:
    def test_all_ok_returns_zero(self) -> None:
        rows = [CheckRow("a", HealthResult.OK), CheckRow("b", HealthResult.OK)]
        assert doctor_exit_code(rows, rows) == 0

    def test_any_failure_returns_one(self) -> None:
        cli = [CheckRow("a", HealthResult.OK), CheckRow("b", HealthResult.NOT_FOUND)]
        assert doctor_exit_code(cli, []) == 1
