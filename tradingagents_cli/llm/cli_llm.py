"""LangChain-compatible chat-model wrappers around the local ``claude``,
``codex``, and ``gemini`` CLIs.

Each wrapper is a :class:`langchain_core.language_models.chat_models.BaseChatModel`
subclass that:
- Flattens an incoming message list to a role-prefixed string prompt.
- Delegates execution to a shared :class:`CliInvoker` (subprocess + retry +
  circuit breaker + JSONL log).
- Returns the sanitized stdout as a single ``AIMessage`` with empty
  ``tool_calls`` — sufficient to satisfy the upstream agents' graph contract
  even though the underlying CLIs cannot themselves do tool-calling.

History note: the original spec mandated ``LLM`` (string-in/string-out) for
simplicity. Upstream agents call ``llm.bind_tools(tools)`` which is a
``BaseChatModel`` method, so we upgraded to ``BaseChatModel`` to unlock
graph runs. ``bind_tools`` is a no-op stub on these wrappers — the CLIs
cannot really invoke tools — but it keeps the chain construction valid.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any, ClassVar, Iterable, Mapping, Optional, Sequence

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import ConfigDict, Field

from tradingagents_cli.llm.invoker import CircuitBreaker, CliInvoker
from tradingagents_cli.llm.logger import JsonlLogger

# ---------------------------------------------------------------------------
# Shared singletons (per-process)
# ---------------------------------------------------------------------------

# One breaker per process — counters are per-CLI internally.
_BREAKER: CircuitBreaker | None = None
_LOGGER: JsonlLogger | None = None


def get_breaker() -> CircuitBreaker:
    global _BREAKER
    if _BREAKER is None:
        _BREAKER = CircuitBreaker(failure_threshold=3, recovery_seconds=120)
    return _BREAKER


def get_logger(log_dir: Path | str = "logs") -> JsonlLogger:
    global _LOGGER
    if _LOGGER is None:
        _LOGGER = JsonlLogger(log_dir=log_dir)
    return _LOGGER


def reset_singletons_for_tests() -> None:
    """Reset module-level singletons. Test-only."""
    global _BREAKER, _LOGGER
    if _LOGGER is not None:
        _LOGGER.close()
    _BREAKER = None
    _LOGGER = None


# Stdin threshold — prompts at or above this size are sent via stdin instead of
# argv to avoid the ~8191-char cmd.exe argument limit on Windows.
DEFAULT_STDIN_THRESHOLD: int = 7000


# ---------------------------------------------------------------------------
# Base wrapper
# ---------------------------------------------------------------------------


class _CLIWrapperBase(BaseChatModel):
    """Common BaseChatModel body shared by the three concrete CLI wrappers."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    cli_name: ClassVar[str] = ""
    executable: str = ""
    model: Optional[str] = None
    timeout: int = 600
    agent_label: Optional[str] = None
    log_dir: str = "logs"
    stdin_threshold: int = Field(default=DEFAULT_STDIN_THRESHOLD)
    tools: list[Any] = Field(default_factory=list)

    # -- subclass hooks ------------------------------------------------------

    def _build_args(self, prompt: str) -> list[str]:
        raise NotImplementedError  # pragma: no cover

    # -- shared internals ----------------------------------------------------

    def _resolve_executable(self) -> str:
        """Resolve via ``shutil.which`` so .cmd shims under ``%APPDATA%\\npm``
        and ``~/.local/bin`` work transparently.
        """
        name = self.executable or self.cli_name
        path = shutil.which(name)
        if not path:
            raise RuntimeError(
                f"CLI not found on PATH: {name!r}. Install it and ensure the "
                f"directory containing it is on PATH (e.g. %APPDATA%\\npm or "
                f"%USERPROFILE%\\.local\\bin)."
            )
        return path

    def _make_invoker(self) -> CliInvoker:
        return CliInvoker(
            cli=self.cli_name,
            timeout_s=self.timeout,
            stdin_threshold=self.stdin_threshold,
            breaker=get_breaker(),
            logger=get_logger(self.log_dir),
            agent_label=self.agent_label,
            model=self.model,
        )

    # -- LangChain BaseChatModel contract -----------------------------------

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        """Flatten the message list to a string prompt and call the CLI."""
        if stop:
            raise ValueError(
                f"{self.cli_name} CLI wrapper does not enforce stop tokens; "
                "handle them in the prompt or post-process."
            )

        # In v2, inject tool instructions if tools are bound.
        if self.tools:
            tool_instr = _format_tools_instruction(self.tools)
            new_messages = list(messages)
            # Find the first SystemMessage to append to, or insert a new one at the start.
            system_idx = -1
            for i, m in enumerate(new_messages):
                if isinstance(m, SystemMessage):
                    system_idx = i
                    break

            if system_idx >= 0:
                new_messages[system_idx] = SystemMessage(
                    content=new_messages[system_idx].content + "\n\n" + tool_instr
                )
            else:
                new_messages.insert(0, SystemMessage(content=tool_instr))
            prompt = _messages_to_prompt(new_messages)
        else:
            prompt = _messages_to_prompt(messages)

        args = self._build_args(prompt)
        text = self._make_invoker().run(args, prompt)

        # In v2, parse for tool calls.
        tool_calls = _parse_tool_calls(text)
        message = AIMessage(content=text, tool_calls=tool_calls)
        return ChatResult(generations=[ChatGeneration(message=message)])

    @property
    def _identifying_params(self) -> Mapping[str, Any]:
        return {
            "cli": self.cli_name,
            "model": self.model,
            "timeout": self.timeout,
            "agent": self.agent_label,
            "tools": [getattr(t, "name", str(t)) for t in self.tools],
        }

    # -- Tool binding -------------------------------------------------------

    def bind_tools(
        self,
        tools: Sequence[Any],
        *,
        tool_choice: Any = None,
        **kwargs: Any,
    ) -> "_CLIWrapperBase":
        """Bind tools to the model and return a clone.

        In v2, this stores the tools so that ``_generate`` can inject their
        definitions into the prompt and parse the CLI's output for tool calls.
        """
        return self.model_copy(update={"tools": list(tools)})

    def with_structured_output(self, *args: Any, **kwargs: Any) -> Any:
        """Decline structured output so upstream uses free-text fallback.

        ``BaseChatModel`` provides a default ``with_structured_output`` that
        relies on tool-calling under the hood. Since our ``bind_tools`` is a
        no-op, the default would silently produce ``None`` fields and force
        the upstream agent to invoke us TWICE (once structured, once free-text)
        — doubling cost for portfolio_manager / trader / research_manager.

        Raising ``NotImplementedError`` here causes ``bind_structured`` in
        ``tradingagents_cli/agents/utils/structured.py`` to catch and return
        ``None``, after which the agent invokes us only once via plain
        ``llm.invoke``.
        """
        raise NotImplementedError(
            f"{self.cli_name} CLI wrapper does not support structured output; "
            "agent will use free-text fallback (this is intentional)."
        )


def _messages_to_prompt(messages: Iterable[BaseMessage]) -> str:
    """Convert a LangChain message list to a role-prefixed flat-text prompt.

    Each turn is delimited so the CLI can distinguish system/user/assistant
    contexts even though it has no native chat memory. We do NOT use the
    OpenAI Chat ML format because some CLIs render those tags literally.

    In v2, this renders tool calls and results so the model can follow its
    own ReAct history.
    """
    parts: list[str] = []
    for msg in messages:
        if isinstance(msg, SystemMessage):
            parts.append(f"### System\n{msg.content}".rstrip())
        elif isinstance(msg, HumanMessage):
            parts.append(f"### User\n{msg.content}".rstrip())
        elif isinstance(msg, AIMessage):
            content = msg.content or ""
            if msg.tool_calls:
                for tc in msg.tool_calls:
                    call_xml = f'<tool_call name="{tc["name"]}">{json.dumps(tc["args"])}</tool_call>'
                    if call_xml not in content:
                        content += f"\n{call_xml}"
            parts.append(f"### Assistant\n{content}".rstrip())
        elif isinstance(msg, ToolMessage):
            parts.append(f"### ToolResult\n{msg.content}".rstrip())
        else:
            # Generic fallback: use type name + content
            parts.append(f"### {type(msg).__name__}\n{getattr(msg, 'content', '')}".rstrip())
    return "\n\n".join(parts)


def _format_tools_instruction(tools: Sequence[Any]) -> str:
    """Generate a ReAct-style instruction for using the provided tools."""
    tool_defs = []
    for tool in tools:
        # LangChain tools provide a name, description, and args schema.
        name = getattr(tool, "name", "unknown")
        desc = getattr(tool, "description", "no description")
        # tool.args is a dict of {param_name: param_info}
        args = getattr(tool, "args", {})
        tool_defs.append(f"- {name}: {desc}. Arguments: {json.dumps(args)}")

    return (
        "### TOOL USE INSTRUCTIONS\n"
        "You have access to the following tools. To call a tool, you MUST use this exact XML format:\n"
        '<tool_call name="tool_name">{"arg_name": "value"}</tool_call>\n\n'
        "Available tools:\n" + "\n".join(tool_defs) + "\n\n"
        "When you use a tool, provide ONLY the <tool_call> tag. "
        "The system will respond with the tool result in the next turn."
    )


def _parse_tool_calls(text: str) -> list[dict[str, Any]]:
    """Parse <tool_call> tags from the LLM response."""
    if not text:
        return []

    # Pattern: <tool_call name="name">JSON_ARGS</tool_call>
    pattern = r'<tool_call\s+name=["\'](.*?)["\']>(.*?)</tool_call>'
    matches = re.findall(pattern, text, re.DOTALL)

    tool_calls = []
    for i, (name, args_str) in enumerate(matches):
        try:
            # Clean up potential markdown formatting inside the tags
            clean_args = args_str.strip()
            if clean_args.startswith("```"):
                # strip code block markers if present
                lines = clean_args.splitlines()
                if len(lines) >= 2:
                    clean_args = "\n".join(lines[1:-1])

            args = json.loads(clean_args)
        except json.JSONDecodeError:
            args = {}

        tool_calls.append({
            "name": name,
            "args": args,
            "id": f"call_{i}_{name}",  # LangChain expects an ID
        })
    return tool_calls


# ---------------------------------------------------------------------------
# Concrete wrappers
# ---------------------------------------------------------------------------


class ClaudeCLILLM(_CLIWrapperBase):
    """Wrapper for the ``claude`` CLI (Anthropic Claude Code)."""

    cli_name: ClassVar[str] = "claude"
    executable: str = "claude"

    @property
    def _llm_type(self) -> str:
        return "claude-cli"

    def _build_args(self, prompt: str) -> list[str]:
        exe = self._resolve_executable()
        # When prompt is large we'll send via stdin; pass a small placeholder
        # in argv so the CLI knows to wait on stdin.
        argv_prompt = prompt if len(prompt) < self.stdin_threshold else "Read the prompt from stdin."
        args: list[str] = [exe, "-p", argv_prompt, "--output-format", "text"]
        if self.model:
            args.extend(["--model", self.model])
        return args


class CodexCLILLM(_CLIWrapperBase):
    """Wrapper for the ``codex`` CLI (OpenAI Codex)."""

    cli_name: ClassVar[str] = "codex"
    executable: str = "codex"

    @property
    def _llm_type(self) -> str:
        return "codex-cli"

    def _build_args(self, prompt: str) -> list[str]:
        exe = self._resolve_executable()
        # --skip-git-repo-check: codex refuses to run outside a "trusted"
        # directory (defined by being inside a git repo). For our research
        # CLI the project may be anywhere on disk, so we always opt out of
        # the check. Future: read this from config if a user wants the
        # safer behaviour.
        base = [exe, "exec", "--skip-git-repo-check"]
        # codex exec reads from stdin when no positional prompt is given.
        # When prompt is small enough to fit in argv, pass it positionally;
        # otherwise OMIT the positional slot so codex falls back to stdin
        # (passing "" as the positional was treated as an explicit empty prompt
        # by some codex versions and could short-circuit the stdin path).
        if len(prompt) < self.stdin_threshold:
            return base + [prompt]
        return base


class GeminiCLILLM(_CLIWrapperBase):
    """Wrapper for the ``gemini`` CLI (Google Gemini)."""

    cli_name: ClassVar[str] = "gemini"
    executable: str = "gemini"

    @property
    def _llm_type(self) -> str:
        return "gemini-cli"

    def _build_args(self, prompt: str) -> list[str]:
        exe = self._resolve_executable()
        # --skip-trust: gemini refuses to run in non-trusted workspaces by
        # default; we always opt out for the same reason as codex's
        # --skip-git-repo-check (research CLI runs from arbitrary paths).
        args: list[str] = [exe, "--skip-trust"]
        # When prompt exceeds stdin_threshold, OMIT -p entirely and let
        # gemini read from stdin. Passing `-p ""` was treated as an
        # explicit empty prompt by some gemini versions and silently sent
        # nothing instead of falling back to stdin (mirrors the Codex
        # rationale at lines 271-279). Review finding I3.
        if len(prompt) < self.stdin_threshold:
            args.extend(["-p", prompt])
        if self.model:
            args.extend(["--model", self.model])
        return args


# ---------------------------------------------------------------------------
# Registry builder
# ---------------------------------------------------------------------------


_CLI_CLASSES: dict[str, type[_CLIWrapperBase]] = {
    "claude": ClaudeCLILLM,
    "codex": CodexCLILLM,
    "gemini": GeminiCLILLM,
}


def build_llm_registry(config: dict) -> dict[str, _CLIWrapperBase]:
    """Build the {cli_name: LLM_instance} registry from a config dict.

    Used by the patched ``TradingAgentsGraph.__init__`` when ``llm_provider`` is
    ``"cli"``. Each instance is unbound to a specific agent — the per-agent
    label is set later in ``setup.py`` when the LLM is dispatched to a node.
    """
    deep_to = int(config.get("deep_timeout", 600))
    return {
        name: cls(timeout=deep_to)
        for name, cls in _CLI_CLASSES.items()
    }
