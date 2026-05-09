"""Tests for the rich-based progress streamer."""

from __future__ import annotations

import io

import pytest
from rich.console import Console

from trading_cli.progress import AgentEvent, ProgressStreamer


def _capture_console() -> tuple[Console, io.StringIO]:
    buf = io.StringIO()
    return Console(file=buf, width=120, force_terminal=False, color_system=None), buf


class TestProgressStreamer:
    def test_success_path(self) -> None:
        console, buf = _capture_console()
        streamer = ProgressStreamer(console=console)
        with streamer.agent("trader", "claude") as event:
            event.set_output_len(2300)
        out = buf.getvalue()
        assert "trader" in out
        assert "claude" in out
        assert "running" in out
        assert "done" in out

    def test_failure_path_reraises(self) -> None:
        console, buf = _capture_console()
        streamer = ProgressStreamer(console=console)
        with pytest.raises(ValueError, match="boom"):
            with streamer.agent("trader", "claude"):
                raise ValueError("boom")
        out = buf.getvalue()
        assert "FAILED" in out
        assert "ValueError" in out

    def test_info(self) -> None:
        console, buf = _capture_console()
        streamer = ProgressStreamer(console=console)
        streamer.info("hello world")
        assert "hello world" in buf.getvalue()


class TestAgentEvent:
    def test_initial_state(self) -> None:
        ev = AgentEvent(agent_label="x", cli="y", started_at=0.0)
        assert ev.output_len == 0

    def test_set_output_len(self) -> None:
        ev = AgentEvent(agent_label="x", cli="y", started_at=0.0)
        ev.set_output_len(123)
        assert ev.output_len == 123
