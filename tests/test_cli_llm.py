"""Unit tests for ClaudeCLILLM, CodexCLILLM, GeminiCLILLM."""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from tradingagents_cli.llm.cli_llm import (
    ClaudeCLILLM,
    CodexCLILLM,
    DEFAULT_STDIN_THRESHOLD,
    GeminiCLILLM,
    _messages_to_prompt,
    build_llm_registry,
)


# ---------------------------------------------------------------------------
# argv construction
# ---------------------------------------------------------------------------


class TestArgvConstruction:
    def test_claude_short_prompt(self, with_fake_cli) -> None:
        llm = ClaudeCLILLM()
        args = llm._build_args("hello")
        assert args[1:] == ["-p", "hello", "--output-format", "text"]
        assert args[0].lower().endswith("claude.cmd")

    def test_claude_with_model(self, with_fake_cli) -> None:
        llm = ClaudeCLILLM(model="claude-opus-4-7")
        args = llm._build_args("hi")
        assert "--model" in args
        assert args[args.index("--model") + 1] == "claude-opus-4-7"

    def test_claude_long_prompt_placeholder(self, with_fake_cli) -> None:
        llm = ClaudeCLILLM()
        long = "x" * (DEFAULT_STDIN_THRESHOLD + 500)
        args = llm._build_args(long)
        # argv carries placeholder; real prompt goes via stdin in run()
        assert args[2] == "Read the prompt from stdin."
        assert long not in " ".join(args)

    def test_codex_short_prompt(self, with_fake_cli) -> None:
        llm = CodexCLILLM()
        args = llm._build_args("hello")
        # --skip-git-repo-check is mandatory; otherwise codex refuses to run
        # outside a git repo with "Not inside a trusted directory".
        assert args[1:] == ["exec", "--skip-git-repo-check", "hello"]

    def test_codex_long_prompt_omits_positional(self, with_fake_cli) -> None:
        llm = CodexCLILLM()
        long = "x" * (DEFAULT_STDIN_THRESHOLD + 1)
        args = llm._build_args(long)
        # OMIT positional prompt for stdin path; --skip-git-repo-check still set.
        assert args[1:] == ["exec", "--skip-git-repo-check"]

    def test_gemini_short_prompt(self, with_fake_cli) -> None:
        llm = GeminiCLILLM()
        args = llm._build_args("hello")
        # --skip-trust mandatory; gemini refuses non-trusted workspaces.
        assert args[1:] == ["--skip-trust", "-p", "hello"]

    def test_gemini_long_prompt_omits_dash_p(self, with_fake_cli) -> None:
        # Review finding I3: passing `-p ""` was treated as an empty prompt
        # by some gemini versions; the stdin path now omits -p entirely.
        llm = GeminiCLILLM()
        long = "x" * (DEFAULT_STDIN_THRESHOLD + 1)
        args = llm._build_args(long)
        assert args[1:] == ["--skip-trust"]
        assert "-p" not in args

    def test_gemini_long_prompt_with_model(self, with_fake_cli) -> None:
        llm = GeminiCLILLM(model="gemini-2.0-flash")
        long = "x" * (DEFAULT_STDIN_THRESHOLD + 1)
        args = llm._build_args(long)
        assert "-p" not in args
        assert "--model" in args
        assert args[args.index("--model") + 1] == "gemini-2.0-flash"

    def test_gemini_with_model(self, with_fake_cli) -> None:
        llm = GeminiCLILLM(model="gemini-2.0-flash")
        args = llm._build_args("hi")
        assert "--model" in args
        assert args[args.index("--model") + 1] == "gemini-2.0-flash"

    def test_missing_executable_raises(self, monkeypatch) -> None:
        monkeypatch.setattr("shutil.which", lambda _: None)
        llm = ClaudeCLILLM()
        with pytest.raises(RuntimeError, match="CLI not found on PATH"):
            llm._build_args("hi")


# ---------------------------------------------------------------------------
# _llm_type
# ---------------------------------------------------------------------------


class TestLlmType:
    def test_claude(self) -> None:
        assert ClaudeCLILLM()._llm_type == "claude-cli"

    def test_codex(self) -> None:
        assert CodexCLILLM()._llm_type == "codex-cli"

    def test_gemini(self) -> None:
        assert GeminiCLILLM()._llm_type == "gemini-cli"


class TestIdentifyingParams:
    def test_includes_cli_model_timeout_agent(self) -> None:
        llm = ClaudeCLILLM(model="claude-opus-4-7", timeout=42, agent_label="trader")
        params = llm._identifying_params
        assert params["cli"] == "claude"
        assert params["model"] == "claude-opus-4-7"
        assert params["timeout"] == 42
        assert params["agent"] == "trader"


# ---------------------------------------------------------------------------
# build_llm_registry
# ---------------------------------------------------------------------------


class TestBuildRegistry:
    def test_default_keys(self) -> None:
        reg = build_llm_registry({"deep_timeout": 600})
        assert set(reg.keys()) == {"claude", "codex", "gemini"}
        assert isinstance(reg["claude"], ClaudeCLILLM)
        assert isinstance(reg["codex"], CodexCLILLM)
        assert isinstance(reg["gemini"], GeminiCLILLM)

    def test_timeout_propagated(self) -> None:
        reg = build_llm_registry({"deep_timeout": 999})
        for llm in reg.values():
            assert llm.timeout == 999


# ---------------------------------------------------------------------------
# End-to-end via fake CLI
# ---------------------------------------------------------------------------


class TestBindToolsStub:
    def test_bind_tools_returns_clone(self) -> None:
        llm = ClaudeCLILLM()
        bound = llm.bind_tools([])
        # Binding returns a clone so the original instance remains clean.
        assert bound is not llm
        assert isinstance(bound, ClaudeCLILLM)

    def test_bind_tools_with_real_tools_doesnt_crash(self) -> None:
        # Simulate the analyst pattern: chain = prompt | llm.bind_tools(tools)
        from langchain_core.tools import tool

        @tool
        def fake_tool(x: str) -> str:
            """fake tool"""
            return x

        llm = ClaudeCLILLM()
        bound = llm.bind_tools([fake_tool])
        assert hasattr(bound, "invoke")  # still chain-compatible


class TestWithStructuredOutputDeclines:
    def test_raises_not_implemented(self) -> None:
        from pydantic import BaseModel

        class Demo(BaseModel):
            x: int

        llm = ClaudeCLILLM()
        with pytest.raises(NotImplementedError, match="claude CLI wrapper"):
            llm.with_structured_output(Demo)

    def test_upstream_bind_structured_handles_it(self) -> None:
        """The upstream `bind_structured` in agents/utils/structured.py must
        catch our NotImplementedError and return None so the agent uses
        the free-text path (single LLM call instead of two)."""
        pytest.importorskip("langgraph")
        from pydantic import BaseModel

        from tradingagents_cli.agents.utils.structured import bind_structured

        class Demo(BaseModel):
            x: int

        llm = ClaudeCLILLM()
        # bind_structured returns None when wrap fails — that's the
        # contract that makes the second call go away.
        assert bind_structured(llm, Demo, "test_agent") is None


class TestMessagesToPrompt:
    def test_system_human_assistant_order_preserved(self) -> None:
        msgs = [
            SystemMessage(content="You are a fundamentals analyst."),
            HumanMessage(content="Analyze TSM"),
            AIMessage(content="Pulling data..."),
            HumanMessage(content="What did you find?"),
        ]
        prompt = _messages_to_prompt(msgs)
        # Order preserved
        assert prompt.index("fundamentals analyst") < prompt.index("Analyze TSM")
        assert prompt.index("Analyze TSM") < prompt.index("Pulling data")
        assert prompt.index("Pulling data") < prompt.index("What did you find")
        # Role markers present
        assert "### System" in prompt
        assert "### User" in prompt
        assert "### Assistant" in prompt

    def test_tool_message_emits_marker(self) -> None:
        msgs = [
            HumanMessage(content="Q"),
            ToolMessage(content="result", tool_call_id="abc"),
        ]
        prompt = _messages_to_prompt(msgs)
        assert "### ToolResult" in prompt
        assert "result" in prompt

    def test_empty_messages(self) -> None:
        assert _messages_to_prompt([]) == ""


class TestToolCallingV2:
    def test_bind_tools_stores_tools(self) -> None:
        from langchain_core.tools import tool

        @tool
        def my_tool(x: int) -> int:
            """sum tool"""
            return x

        llm = ClaudeCLILLM()
        bound = llm.bind_tools([my_tool])
        assert bound is not llm  # should be a clone
        assert bound.tools == [my_tool]
        assert "my_tool" in str(bound._identifying_params["tools"])

    def test_generate_injects_instructions(self, with_fake_cli, tmp_log_dir) -> None:
        from langchain_core.tools import tool

        @tool
        def my_tool(x: int) -> int:
            """sum tool"""
            return x

        llm = ClaudeCLILLM(log_dir=str(tmp_log_dir)).bind_tools([my_tool])
        
        with patch.object(llm, "_make_invoker") as mock_invoker:
            mock_invoker.return_value.run.return_value = "OK"
            llm.invoke("hello")
            
            # Verify prompt injection
            args, prompt = mock_invoker.return_value.run.call_args[0]
            assert "### TOOL USE INSTRUCTIONS" in prompt
            assert "my_tool" in prompt
            assert "<tool_call" in prompt

    def test_parse_tool_calls_from_output(self, with_fake_cli, tmp_log_dir, monkeypatch, tmp_path) -> None:
        llm = ClaudeCLILLM(log_dir=str(tmp_log_dir))
        
        # Simulate output with a tool call
        output = 'Thought: I need data.\n<tool_call name="get_fundamentals">{"ticker": "AAPL"}</tool_call>'
        fixture = tmp_path / "tool_call.json"
        fixture.write_text(
            f'{{"stdout": {json.dumps(output)}, "stderr": "", "exit_code": 0}}',
            encoding="utf-8",
        )
        monkeypatch.setenv("FAKE_CLI_FIXTURE", str(fixture))
        
        result = llm.invoke("hello")
        assert len(result.tool_calls) == 1
        assert result.tool_calls[0]["name"] == "get_fundamentals"
        assert result.tool_calls[0]["args"] == {"ticker": "AAPL"}
        assert "call_0_get_fundamentals" in result.tool_calls[0]["id"]

    def test_messages_to_prompt_renders_history(self) -> None:
        msgs = [
            AIMessage(content="Thinking...", tool_calls=[{"name": "t1", "args": {"a": 1}, "id": "1"}]),
            ToolMessage(content="Result", tool_call_id="1"),
        ]
        prompt = _messages_to_prompt(msgs)
        assert '<tool_call name="t1">{"a": 1}</tool_call>' in prompt
        assert "### ToolResult\nResult" in prompt
    def test_invoke_returns_sanitized_stdout(
        self, with_fake_cli, fixture_env, tmp_log_dir
    ) -> None:
        llm = ClaudeCLILLM(log_dir=str(tmp_log_dir))
        result = llm.invoke("hello")
        # BaseChatModel.invoke returns AIMessage; fixture_env defines
        # stdout="FAKE_OK\n"; sanitizer strips trailing \n.
        assert result.content == "FAKE_OK"
        assert result.tool_calls == []

    def test_invoke_handles_ansi_in_output(
        self, with_fake_cli, monkeypatch, tmp_log_dir, tmp_path
    ) -> None:
        fixture = tmp_path / "ansi.json"
        fixture.write_text(
            '{"stdout": "\\u001b[31mok\\u001b[0m\\n", "stderr": "", "exit_code": 0}',
            encoding="utf-8",
        )
        monkeypatch.setenv("FAKE_CLI_FIXTURE", str(fixture))
        llm = ClaudeCLILLM(log_dir=str(tmp_log_dir))
        result = llm.invoke("hello")
        assert result.content == "ok"

    def test_invoke_raises_on_auth_failure(
        self, with_fake_cli, monkeypatch, tmp_log_dir, tmp_path
    ) -> None:
        from tradingagents_cli.llm.invoker import CliAuthError

        fixture = tmp_path / "auth.json"
        fixture.write_text(
            '{"stdout": "", "stderr": "401 unauthorized\\n", "exit_code": 1}',
            encoding="utf-8",
        )
        monkeypatch.setenv("FAKE_CLI_FIXTURE", str(fixture))
        llm = ClaudeCLILLM(log_dir=str(tmp_log_dir))
        with pytest.raises(CliAuthError):
            llm.invoke("hello")
