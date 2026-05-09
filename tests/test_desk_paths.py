"""Tests for cross-platform path resolution."""

from __future__ import annotations

from pathlib import Path

import pytest


def test_data_dir_writable(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))  # POSIX-style override
    # On Windows, platformdirs ignores XDG_DATA_HOME, but data_dir still must be writable.
    from trading_desk.paths import data_dir

    p = data_dir()
    assert p.is_dir()
    probe = p / ".trading-desk-test-probe"
    probe.write_text("x", encoding="utf-8")
    probe.unlink()


def test_project_root_env_override(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("TRADING_DESK_PROJECT", str(tmp_path))
    from trading_desk.paths import project_root

    assert project_root() == tmp_path.resolve()


def test_project_root_explicit_override_wins(tmp_path: Path, monkeypatch) -> None:
    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.setenv("TRADING_DESK_PROJECT", str(tmp_path))
    from trading_desk.paths import project_root

    assert project_root(override=str(other)) == other.resolve()


def test_outputs_and_logs_dirs(tmp_path: Path) -> None:
    from trading_desk.paths import logs_dir, outputs_dir

    assert outputs_dir(tmp_path) == tmp_path / "outputs"
    assert logs_dir(tmp_path) == tmp_path / "logs"
