# Multi-Agent Trading Research CLI — Implementation Prompt

> Paste this into Claude Code (or Codex / Gemini CLI) at the root of an empty
> directory. The implementing agent should follow it end-to-end and ask
> clarifying questions only when something is genuinely ambiguous.

---

## 0. Mission

Build a **Python CLI for multi-agent stock research** that combines:

1. The agent architecture from **TradingAgents**
   (`https://github.com/TauricResearch/TradingAgents`, Apache-2.0)
   — analysts, bull/bear researchers, trader, risk manager, portfolio manager.
2. The **multi-CLI orchestration pattern** inspired by **claude-octopus**
   (`https://github.com/nyldn/claude-octopus`, MIT) — instead of calling LLM
   APIs, dispatch each agent to a local CLI tool (`claude`, `codex`, `gemini`)
   running under the user's existing subscription.

The output is **a single Python CLI** the user can run on Windows:

```
trading-cli analyze TSM --date 2026-05-06 --depth deep
trading-cli doctor
```

It is **research-only**. It must never place real orders.

---

## 1. Read these first (do not skip)

Before writing any code, fetch and read:

- `https://github.com/TauricResearch/TradingAgents/blob/main/README.md`
- `https://github.com/TauricResearch/TradingAgents/blob/main/tradingagents/graph/trading_graph.py`
- `https://github.com/TauricResearch/TradingAgents/blob/main/tradingagents/default_config.py`
- The `tradingagents/agents/` directory tree to understand how each agent is
  structured (prompts, tool calls, state contracts).
- `https://github.com/nyldn/claude-octopus/blob/main/README.md` for the
  philosophy of role-based provider assignment.

Confirm in your response that you have read these before proceeding to design.

---

## 2. Architecture overview

```
                        ┌────────────────────────────┐
   user ──── CLI ──────▶│   trading_cli/main.py      │
                        │   (Click entrypoint)       │
                        └─────────────┬──────────────┘
                                      │
                                      ▼
                        ┌────────────────────────────┐
                        │   TradingAgentsGraph       │  ← forked from TradingAgents,
                        │   (LangGraph, patched)     │    with `provider="cli"` added
                        └─────────────┬──────────────┘
                                      │
                                      ▼
                        ┌────────────────────────────┐
                        │  Per-agent LLM dispatcher  │  ← reads agent_cli_mapping
                        └──┬─────────┬──────────┬────┘
                           │         │          │
                  ┌────────▼──┐  ┌───▼──────┐  ┌▼────────┐
                  │ ClaudeCLI │  │ CodexCLI │  │GeminiCLI │
                  │   LLM     │  │   LLM    │  │   LLM   │
                  └────┬──────┘  └────┬─────┘  └────┬────┘
                       │              │             │
                       ▼              ▼             ▼
                  subprocess       subprocess   subprocess
                  `claude -p`      `codex exec` `gemini -p`
```

Key design decision: **each CLI is wrapped as a LangChain-compatible LLM
class**, so the existing TradingAgents LangGraph code keeps working with
minimal patches.

---

## 3. Deliverables (in order)

### 3.1 `tradingagents/llm/cli_llm.py` — CLI wrapper layer

Three classes, all subclassing `langchain_core.language_models.llms.LLM`:

- `ClaudeCLILLM(model: str = "claude-opus-4-7", timeout: int = 600)`
- `CodexCLILLM(timeout: int = 600)`
- `GeminiCLILLM(model: str | None = None, timeout: int = 600)`

Each must:

1. Implement `_call(self, prompt: str, stop=None, **kwargs) -> str`.
2. Resolve the executable with `shutil.which(...)` so `.cmd` shims on Windows
   work. Raise a clear `RuntimeError` if not found, naming the missing CLI.
3. Use `subprocess.run(..., shell=False, capture_output=True, text=True,
   encoding="utf-8", errors="replace", timeout=self.timeout,
   env={**os.environ, "PYTHONIOENCODING": "utf-8"})`.
4. **Handle long prompts**: if `len(prompt) > 8000`, send via `stdin` instead
   of as an argv argument (Windows cmd has a hard limit).
5. **Sanitize output** before returning: strip ANSI escape codes, remove any
   `<think>...</think>` blocks (Codex/Claude reasoning leakage), trim
   leading/trailing whitespace.
6. **Retry policy**: 3 attempts on `subprocess.TimeoutExpired` or non-zero exit
   code, exponential backoff (2s, 8s, 30s). Surface the *last* stderr in the
   final exception — never swallow it.
7. **Log every call** to `logs/cli_calls.jsonl` with one JSON object per line:
   `{ts, cli, agent, model, prompt_sha256, prompt_len, latency_ms, status,
   output_len, error?}`. Use `pathlib.Path` and create the directory if
   missing. Never log the full prompt or output (privacy + log size).
8. Provide a `_llm_type` property returning `"claude-cli"`, `"codex-cli"`, or
   `"gemini-cli"`.

Headless invocation reference (verify against the installed version with
`<cli> --help` before relying on these flags):

| CLI    | Likely command                              | Notes                          |
|--------|---------------------------------------------|--------------------------------|
| Claude | `claude -p "<prompt>" --output-format text` | `--model <name>` to pin model  |
| Codex  | `codex exec "<prompt>" --quiet`             | Outputs to stdout              |
| Gemini | `gemini -p "<prompt>"`                      | Or `--prompt`, version-dependent |

If a flag has changed in the installed CLI version, **fix the wrapper, do not
silently degrade**.

### 3.2 Patch `tradingagents/graph/trading_graph.py`

Add a new branch to the LLM provider selection:

```python
elif config["llm_provider"].lower() == "cli":
    from tradingagents.llm.cli_llm import ClaudeCLILLM, CodexCLILLM, GeminiCLILLM
    cli_classes = {
        "claude": ClaudeCLILLM,
        "codex": CodexCLILLM,
        "gemini": GeminiCLILLM,
    }
    self.deep_thinking_llm = cli_classes[config["deep_think_cli"]](
        timeout=config.get("deep_timeout", 600)
    )
    self.quick_thinking_llm = cli_classes[config["quick_think_cli"]](
        timeout=config.get("quick_timeout", 180)
    )
```

Also add a per-agent override mechanism: when an agent node runs, check
`config["agent_cli_mapping"]` and, if an entry exists for that agent, use that
CLI for that node specifically. This lets news/sentiment go to Gemini (long
context) while risk/PM go to Claude (reasoning).

Keep the patch surgical. Do not refactor unrelated code.

### 3.3 `tradingagents/default_config.py` additions

Append (do not replace) these keys:

```python
"llm_provider": "cli",            # was "openai" — switch the default
"deep_think_cli": "claude",
"quick_think_cli": "gemini",
"deep_timeout": 600,
"quick_timeout": 180,

"agent_cli_mapping": {
    "fundamentals_analyst": "claude",   # synthesis-heavy
    "sentiment_analyst":    "gemini",   # long social-media context
    "news_analyst":         "gemini",   # long news context
    "technical_analyst":    "codex",    # numeric / code-leaning
    "bull_researcher":      "claude",
    "bear_researcher":      "gemini",   # deliberately different model for diversity
    "trader":               "claude",
    "risk_manager":         "claude",
    "portfolio_manager":    "claude",   # final decision
},
```

### 3.4 `trading_cli/main.py` — Click entrypoint

Commands:

```
trading-cli analyze <TICKER> --date YYYY-MM-DD
                              [--depth quick|standard|deep]
                              [--debate-rounds N]
                              [--output PATH]
                              [--config PATH]

trading-cli doctor          # health check
trading-cli config show     # print resolved config
```

`analyze` behaviour:

- Validates ticker format and date.
- Streams progress to stdout in this style:
  ```
  [09:14:02]  fundamentals_analyst  → claude   running...
  [09:14:48]  fundamentals_analyst  → claude   done (46s, 2.1k tokens out)
  [09:14:48]  sentiment_analyst     → gemini   running...
  ```
- Writes the final report to `outputs/{TICKER}_{DATE}.md` (default) containing:
  1. Run metadata (date, depth, CLIs used)
  2. Each analyst's full report
  3. Bull-vs-bear debate transcript
  4. Trader's proposed action
  5. Risk manager's assessment
  6. **Final PM decision** (`BUY` / `HOLD` / `SELL`) with rationale
  7. Disclaimer footer (see §5)
- Returns exit code 0 on success, 1 on partial failure (some agents failed but
  a decision was reached), 2 on hard failure (no decision possible).

`doctor` behaviour: verify that `claude`, `codex`, `gemini` are on PATH and
respond to `--version` (or the closest equivalent), and that `outputs/` and
`logs/` are writable. Print a clear table; exit 1 if anything is missing.

### 3.5 Tests (`tests/`)

Unit tests:
- `test_cli_llm.py` — mock `subprocess.run` to verify command construction,
  encoding, timeout, retry, sanitization (ANSI / `<think>` / whitespace), and
  stdin fallback for long prompts.
- `test_config.py` — invalid CLI names in `agent_cli_mapping` raise on load.
- `test_logging.py` — log file format is valid JSONL and never contains the
  full prompt.

One end-to-end integration test using a fake CLI (a tiny Python script that
echoes a canned response) to verify wiring without touching real LLM
subscriptions.

### 3.6 `README.md`

Sections: install (uv / pip), prerequisites (which CLIs and how to log in),
quickstart, agent → CLI mapping table, troubleshooting (Windows encoding,
PATH, timeout tuning), disclaimer, license, attribution to TradingAgents and
claude-octopus.

---

## 4. Hard constraints

### 4.1 Windows compatibility (the user is on Windows)

- All paths via `pathlib.Path`.
- All file I/O explicit `encoding="utf-8"`.
- Always `subprocess.run(..., shell=False, ...)` with a list of args.
- Never assume `python` is on PATH; if you need to spawn Python, use
  `sys.executable`.
- CLI binaries may be `.cmd` shims under
  `C:\Users\<user>\.local\bin\` or `%APPDATA%\npm\` — `shutil.which`
  handles this, hand-rolled path joins do not.

### 4.2 Stateless CLI calls

LangGraph state can be large. Each CLI call is stateless — each prompt must
include exactly the slice of state that agent needs and nothing more. Build a
small `PromptBuilder` helper that, per agent, composes a prompt from a
template + the relevant state fields. **Do not stuff the full graph state
into every prompt.**

If a per-agent prompt would exceed ~100k chars, run a summarization pre-pass
(also via the CLI layer) and feed the summary instead. Log the summarization
event.

### 4.3 Failure handling

- Never silently switch CLIs on failure. The mapping is intentional.
- On agent failure: capture the error, mark that agent's section in the
  output as `[unavailable: <reason>]`, continue with the rest. Only fail the
  whole run if the *portfolio manager* (final decision node) fails.
- Always print actionable error messages: which CLI, which agent, what the
  underlying stderr said, what the user can try next.

### 4.4 Out of scope — do not build

- Real order execution.
- Backtesting harness (mention as future work).
- Web UI.
- New agent types beyond what TradingAgents already defines.
- Auto-installer for `claude` / `codex` / `gemini` — assume they're already
  installed and authenticated.

---

## 5. Mandatory disclaimer

Print this on `analyze` startup and include it as the footer of every report
file. Use this exact wording (in both languages):

> ⚠️  **Research only — not financial advice.**
> This tool generates trading research using LLM agents. LLM analyses can be
> confidently wrong, miss key information, or hallucinate citations. Verify
> every claim against primary sources before any real-money decision. The
> authors accept no liability for losses.
>
> ⚠️ **僅供研究參考,並非投資建議。**
> 本工具由多個 LLM 代理人產生交易研究內容,LLM 分析可能信心十足卻完全錯誤、
> 遺漏關鍵資訊,或捏造引用來源。在做任何真實資金決策前,請務必透過原始資料
> 來源驗證每一項論點。作者對任何損失概不負責。

---

## 6. Recommended implementation order

Follow this sequence — **do not skip ahead**, each step de-risks the next:

1. **Project skeleton** — `pyproject.toml`, dirs, empty modules, `uv` lock.
2. **`cli_llm.py` + unit tests** — fully working in isolation, mocked
   subprocess. No TradingAgents dependency yet.
3. **`doctor` command** — proves the three CLIs work on the user's actual
   machine before any further work.
4. **Manual smoke test** — a 20-line script that imports `ClaudeCLILLM` and
   asks it "Say hello." Verify on the user's machine, capture any wrapper
   bugs early.
5. **TradingAgents fork + minimal patch** — wire only the
   `fundamentals_analyst` to use the CLI layer. Run end-to-end on one ticker.
   Verify the report file exists and contains real analysis.
6. **Roll out remaining agents** one mapping at a time, running a smoke test
   after each.
7. **Polish**: progress display, colored output, exit codes, README.
8. **Tests**: bring coverage on `cli_llm` to ≥90%; integration test green.

After step 5, **stop and show the user the first end-to-end report** before
spending time on remaining agents. Course-correct based on their feedback.

---

## 7. What to ask the user before starting

Confirm these once at the start, then proceed:

1. Are `claude`, `codex`, and `gemini` all installed and authenticated, or
   should the implementation gracefully degrade when one is missing?
2. Preferred package manager — `uv` (recommended), `poetry`, or plain `pip`?
3. Project location — confirm where to scaffold (e.g.
   `C:\Users\fredd\Desktop\project\trading-cli`).
4. Default ticker universe for testing — TSM, NVDA, 2330.TW, something else?

Do not ask anything else preemptively. Make reasonable defaults and document
them in the README.

---

## 8. Definition of done

- `trading-cli doctor` passes on Windows.
- `trading-cli analyze TSM --date 2026-05-06` produces a markdown report
  containing all sections from §3.4, with at least the analyst, trader, and
  PM nodes populated by real CLI output.
- `pytest` green, coverage ≥90% on `cli_llm.py`.
- README explains setup, usage, and troubleshooting clearly enough that
  someone other than the author could run it.
- The disclaimer in §5 appears on startup and in every report.
- No real-money trading code anywhere in the repo.
