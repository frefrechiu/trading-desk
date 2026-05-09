"""End-to-end integration test using the fake CLI shim.

Per spec §3.5: 'verify wiring without touching real LLM subscriptions.'

This exercises the full call path:

    LangChain LLM.invoke
      → CliInvoker.run
      → subprocess.Popen(<fake_cli.py via .cmd shim>)
      → JSONL log written

It is marked ``integration`` so a developer can opt out with
``-m 'not integration'`` if they don't have Python+the .cmd shims set up.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from tradingagents_cli.llm.cli_llm import (
    ClaudeCLILLM,
    CodexCLILLM,
    GeminiCLILLM,
    reset_singletons_for_tests,
)


@pytest.mark.integration
class TestEndToEndFakeCli:
    def test_three_clis_round_trip(
        self, with_fake_cli, monkeypatch, tmp_path
    ) -> None:
        """Each wrapper successfully invokes its fake CLI and returns text."""
        # Set up a single fixture for all three CLIs (they all call the same
        # fake_cli.py via different .cmd shims).
        fixture = tmp_path / "fixture.json"
        fixture.write_text(
            '{"stdout": "INTEG_OK\\n", "stderr": "", "exit_code": 0}',
            encoding="utf-8",
        )
        monkeypatch.setenv("FAKE_CLI_FIXTURE", str(fixture))
        log_dir = tmp_path / "logs"

        for cls in (ClaudeCLILLM, CodexCLILLM, GeminiCLILLM):
            reset_singletons_for_tests()
            llm = cls(log_dir=str(log_dir), agent_label="test_agent")
            out = llm.invoke("hello")
            # BaseChatModel.invoke returns AIMessage with .content + .tool_calls
            assert out.content == "INTEG_OK", f"{cls.__name__} returned {out!r}"
            assert out.tool_calls == []

    def test_jsonl_log_records_all_three(
        self, with_fake_cli, monkeypatch, tmp_path
    ) -> None:
        fixture = tmp_path / "fixture.json"
        fixture.write_text(
            '{"stdout": "OK\\n", "stderr": "", "exit_code": 0}',
            encoding="utf-8",
        )
        monkeypatch.setenv("FAKE_CLI_FIXTURE", str(fixture))
        log_dir = tmp_path / "logs"

        # All three share one logger singleton this run.
        reset_singletons_for_tests()
        for cls, label in [
            (ClaudeCLILLM, "fundamentals_analyst"),
            (CodexCLILLM, "market_analyst"),
            (GeminiCLILLM, "news_analyst"),
        ]:
            cls(log_dir=str(log_dir), agent_label=label).invoke("hi")

        log_files = list(log_dir.glob("cli_calls.*.jsonl"))
        assert len(log_files) == 1
        records = [
            json.loads(line)
            for line in log_files[0].read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        assert len(records) == 3
        agents = {r["agent"] for r in records}
        assert agents == {"fundamentals_analyst", "market_analyst", "news_analyst"}
        clis = {r["cli"] for r in records}
        assert clis == {"claude", "codex", "gemini"}
        # No raw prompt content in the log
        for r in records:
            assert "hi" not in r.get("prompt_sha256", "")
            assert "stderr_tail" not in r  # no error
            assert r["status"] == "ok"

    def test_fake_cli_failure_propagates_as_cli_error(
        self, with_fake_cli, monkeypatch, tmp_path
    ) -> None:
        from tradingagents_cli.llm.invoker import CliExitError

        fixture = tmp_path / "fail.json"
        fixture.write_text(
            '{"stdout": "", "stderr": "boom\\n", "exit_code": 99}',
            encoding="utf-8",
        )
        monkeypatch.setenv("FAKE_CLI_FIXTURE", str(fixture))
        log_dir = tmp_path / "logs"

        reset_singletons_for_tests()
        llm = ClaudeCLILLM(log_dir=str(log_dir))
        with pytest.raises(CliExitError):
            llm.invoke("hi")
