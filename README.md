# Multi-Agent Trading Research CLI

> ⚠️  **Research only — not financial advice.**
> This tool generates trading research using LLM agents. LLM analyses can be confidently wrong, miss key information, or hallucinate citations. Verify every claim against primary sources before any real-money decision. The authors accept no liability for losses.
>
> ⚠️ **僅供研究參考,並非投資建議。**
> 本工具由多個 LLM 代理人產生交易研究內容,LLM 分析可能信心十足卻完全錯誤、遺漏關鍵資訊,或捏造引用來源。在做任何真實資金決策前,請務必透過原始資料來源驗證每一項論點。作者對任何損失概不負責。

A Python CLI for multi-agent stock research that combines:

1. The agent architecture from **[TradingAgents](https://github.com/TauricResearch/TradingAgents)**
   (Apache-2.0) — analysts, bull/bear researchers, trader, three risk debators, portfolio manager.
2. The role-based dispatch pattern from **[claude-octopus](https://github.com/nyldn/claude-octopus)** (MIT) —
   instead of calling LLM APIs, each agent role is dispatched to a local CLI tool
   (`claude`, `codex`, `gemini`) running under your existing subscriptions.

The result: a single Python CLI you can run on Windows that produces a markdown
research report combining synthesis from any of three model families.

**Verified end-to-end** on Windows 11 (Python 3.10, cp950 system codepage):
a `--depth quick --config examples/all-claude.json` run on TSM/2026-05-06 produced
a 728-line / 100 KB report in 16.8 min (12 agents, all OK), ending in a structured
"Overweight" rating from the Portfolio Manager with a 55/25/20% tranche execution plan.

## Quickstart

```powershell
pip install -e .
trading-cli setup      # pick your AI provider: CLI login or API key
trading-cli analyze NVDA --date 2026-07-03
```

`trading-cli setup` shows which provider CLIs are installed and logged in
(enter `L <n>` to launch a login right there), or stores an API key in
`~/.tradingagents/credentials.env` and picks sensible models. Running
`analyze` in an interactive terminal with no saved setup offers the wizard
automatically. API mode needs the SDK extra: `pip install -e .[api]`.
Power users: `--no-user-config` ignores the saved setup; `TRADINGAGENTS_HOME`
relocates it; `trading-cli setup --mode api --provider anthropic --yes`
scripts it.

## Install

### With pip (Python 3.10+)

```powershell
pip install -e .
pip install -e .[dev]   # optional: test/dev tools
pip install -e .[pdf]   # optional: weasyprint PDF backend (needs GTK on Windows)
```

PDF export is on by default (uses local Edge/Chrome when weasyprint is
absent). Without the `pdf` extra, PDF export uses a locally installed
Chrome/Edge in headless mode (Edge ships with Windows 11, so this usually
works with zero extra installs). `trading-cli doctor` shows which PDF
backends are available.

### With uv

```powershell
uv venv
uv pip install -e .[dev]
```

## Prerequisites

You need these three CLIs already installed, on PATH, and authenticated:

| CLI | Install | Login | Required flag |
|-----|---------|-------|---------------|
| `claude` | <https://docs.anthropic.com/en/docs/claude-code/setup> | `claude /login` | (none) |
| `codex`  | `npm install -g @openai/codex` | `codex login` | `--skip-git-repo-check` (auto-injected) |
| `gemini` | `npm install -g @google/gemini-cli` | `gemini` (interactive OAuth) | `--skip-trust` (auto-injected) |

The `--skip-git-repo-check` and `--skip-trust` flags are added automatically by
the wrapper because `codex` and `gemini` refuse to run outside "trusted"
directories by default. If you have stronger sandboxing requirements, modify
`tradingagents_cli/llm/cli_llm.py` accordingly.

Run `trading-cli doctor` to confirm all three CLIs are reachable and that
`outputs/` and `logs/` are writable.

> **Codex on native Windows is documented as experimental** by OpenAI. If you
> hit issues (auth flow, subprocess hangs, weird Unicode), run the CLI under
> WSL or remap codex-bound agents to `claude`/`gemini` in your config.

## Two interfaces

This package ships two console scripts after `pip install -e .`:

- **`trading-cli`** — one-shot command-line invocation. Best for scripting and CI.
- **`trading-desk`** — Rich TUI dashboard with persistent watchlist, history browser,
  live runner, and report viewer. Best for interactive use.

Both share the same backend, config, logs, and outputs.

## Quickstart — `trading-cli` (one-shot)

### Option A — single-CLI (fastest, deterministic)

```powershell
trading-cli doctor
trading-cli analyze TSM --date 2026-05-06 --depth quick --config examples/all-claude.json
```

The `examples/all-claude.json` overrides every agent to use `claude`.
Wall-clock: ~17 min for 12 agents at quick depth.

### Option B — diversified (multi-CLI, slower, more model diversity)

```powershell
trading-cli doctor
trading-cli analyze TSM --date 2026-05-06 --depth quick
```

Default `agent_cli_mapping` (in `tradingagents_cli/default_config.py`) routes:
- Synthesis-heavy roles (`fundamentals_analyst`, `bull_researcher`, `trader`,
  `portfolio_manager`, `research_manager`, `conservative_debator`) → claude
- Long-context / news roles (`news_analyst`, `social_media_analyst`,
  `bear_researcher`, `aggressive_debator`) → codex
- Numeric / indicator roles (`market_analyst`, `neutral_debator`) → codex

⚠️ Gemini's individual-account CLI was retired by Google (Antigravity
migration); it is no longer in the defaults but remains supported via
--config.

### Output layout

Each run gets a collision-safe run ID (`YYYYMMDDTHHMMSS-xxxx`) and produces:

```
reports/
  {TICKER}_{DATE}_{RUN_ID}.md        # human-readable markdown report

outputs/
  {TICKER}_{DATE}_{RUN_ID}/
    report.html                      # rendered from the markdown (print stylesheet)
    report.pdf                       # default (auto backend; skipped when none available)
    result.json                      # machine-readable run result (schema_version 1.0)
    manifest.json                    # config, model assignments, timings, artifact paths
```

All artifacts are written atomically; reruns of the same ticker+date get a
new run ID and never overwrite previous runs. `result.json` and
`manifest.json` are Pydantic-validated (`trading_cli/exporters/models.py`).
HTML/PDF are derived from the markdown text: LLM output is treated as
untrusted, so raw HTML in it is escaped, and the page ships a restrictive
CSP with no scripts. If HTML or PDF generation fails, the markdown and JSON
artifacts are kept and the run reports partial success (exit 1).

JSONL call logs go to `logs/cli_calls.<pid>.jsonl` (per-PID files; merge with
`python -m tradingagents_cli.llm.merge_logs --log-dir logs --out logs/combined.jsonl`).

Exit codes:

- `0` — clean run, all agents OK, PM produced a decision, no validation issues
- `1` — partial: report written but at least one agent failed, PM output
  failed validation, or an optional HTML/PDF export failed
- `2` — hard failure: no decision possible

### Commands

```
trading-cli analyze <TICKER> --date YYYY-MM-DD
                              [--depth quick|standard|deep]
                              [--debate-rounds N]
                              [--output PATH]
                              [--config PATH]
                              [--formats md,html,pdf,json]   # default: md,html,pdf,json
                              [--reports-dir PATH]           # default: reports/
                              [--outputs-dir PATH]           # default: outputs/
                              [--pdf-backend auto|weasyprint|chromium]
                              [--fallback-cli claude|codex|gemini]
                              [--preflight | --no-preflight] # default: preflight on

trading-cli doctor [--canary] [--config PATH]
trading-cli config show
```

Provider preflight: before the (15-30 min) graph run, `analyze` sends a tiny
canary prompt to each provider in the active `agent_cli_mapping`. A provider
that fails auth/eligibility (e.g. gemini's "migrate to Antigravity" error)
aborts the run immediately with a clear message — or, with an explicit
`--fallback-cli claude`, its agents are loudly remapped to the fallback
(recorded in `result.json` `requested_providers`/`effective_providers` and the
manifest's `requested_model_assignments`; never silent). Failed runs still
produce all artifacts, with a `## Run Failure` section naming the provider,
affected agent, error, per-agent completed/failed/skipped statuses, and the
recovery commands. `trading-cli doctor --canary` runs the same probes
standalone. The preflight covers every provider the config can invoke —
including `quick_think_cli`/`deep_think_cli`, which handle out-of-node calls
like the pre-graph memory reflection — and the fallback remaps those keys
too. For a persistent fallback (e.g. for `trading-desk` runs), set
`"fallback_cli": "claude"` in your `--config` JSON; the CLI flag overrides it.

Examples:

```powershell
# default: markdown + HTML + JSON artifacts
trading-cli analyze TSM --date 2026-05-06 --depth quick

# add a PDF (requires weasyprint extra OR a local Chrome/Edge)
trading-cli analyze TSM --date 2026-05-06 --formats md,html,pdf,json

# custom artifact locations
trading-cli analyze TSM --date 2026-05-06 --reports-dir D:\research\reports --outputs-dir D:\research\outputs

# legacy mode: exactly one markdown file, nothing else (pre-multi-format behaviour)
trading-cli analyze TSM --date 2026-05-06 --output outputs\TSM_2026-05-06.md
```

### Migration notes (multi-format layout)

- **Old behaviour**: one file at `outputs/{TICKER}_{DATE}.md`, silently
  overwritten on rerun. **New default**: the layout above, rerun-safe.
- `--output PATH` *without* `--formats` reproduces the old behaviour exactly
  (single markdown file at PATH, no other artifacts). With `--formats`, the
  markdown goes to PATH and the other artifacts to the outputs dir.
- Existing `outputs/*.md` reports remain visible in the TUI's History pane;
  new runs are discovered through their `manifest.json` instead of filename
  parsing.
- Agent prompt text now lives in `tradingagents_cli/prompts/**/*.md` (YAML
  frontmatter: `id`, `version`, `output_schema`, `placeholders`). Tools,
  graph wiring, and Pydantic schemas remain in Python. Prompt files are
  packaged into wheels; the loader validates placeholders at load time.

## Quickstart — `trading-desk` (interactive TUI)

```powershell
trading-desk                                # default depth=quick
trading-desk --depth deep                   # override depth
trading-desk --config examples/all-claude.json  # override per-agent CLI mapping
```

The TUI has four panes:

| Pane | What you do there |
|---|---|
| **Watchlist** (sidebar) | Tickers you care about. Press `a` to add, `Delete` to remove, `Enter` to open the latest report. |
| **Runner** (tab) | Live view of an in-progress analysis: progress bar (0/12 → 12/12 with ETA), per-agent status table, chronological log. |
| **History** (tab) | All reports (manifest-based runs + legacy `outputs/*.md`) sorted newest-first. `Enter` to open. |
| **Report** (tab) | Markdown viewer with TOC. `n`/`p` to flip through reports; `o`/`v`/`f` open the Markdown/HTML/PDF artifact in the OS default app. |

Key bindings:

```
a          add ticker to watchlist
r          run analysis on selected ticker
Esc        cancel running analysis (kills the trading-cli subprocess tree)
?          show help toast
n / p      next / previous report (in Report pane)
o / v / f  open Markdown / HTML / PDF artifact externally (in Report pane)
F5         refresh history pane
q          quit
```

Watchlist state is persisted at `%LOCALAPPDATA%\trading-desk\watchlist.json` on
Windows (`~/.local/share/trading-desk/` on Linux, `~/Library/Application
Support/trading-desk/` on macOS). The file is locked across processes and
written atomically — running two `trading-desk` instances simultaneously
won't corrupt it.

> **TUI form-factor note**: a single ticker analysis takes 15-30 minutes
> wall-clock. The TUI is most valuable for the first minute (confirming
> dispatch) and the final minute (reading the report). For the long middle,
> you can leave the terminal in the background — the runner pane keeps
> updating, and the analysis won't be interrupted unless you quit the TUI.

## Agent → CLI mapping

The implementation prompt described an aspirational set of agent names
(`sentiment_analyst`, `technical_analyst`, `risk_manager`); upstream
TradingAgents uses domain-grounded names instead. The default
`agent_cli_mapping` honours upstream's reality:

| Upstream agent | Spec equivalent | Default CLI | Why |
|----------------|-----------------|-------------|-----|
| `fundamentals_analyst` | fundamentals_analyst | `claude` | Synthesis-heavy reasoning |
| `market_analyst` | technical_analyst | `codex` | Numeric / indicator-heavy |
| `news_analyst` | news_analyst | `codex` | Long news context windows |
| `social_media_analyst` | sentiment_analyst | `codex` | Long social-media context |
| `bull_researcher` | bull_researcher | `claude` | Argumentation |
| `bear_researcher` | bear_researcher | `codex` | Different model on purpose for diversity |
| `research_manager` | (new in upstream) | `claude` | Synthesis between bull and bear |
| `trader` | trader | `claude` | Decision sketch |
| `aggressive_debator` | risk_manager (one of three) | `codex` | Risk view diversity |
| `conservative_debator` | risk_manager (one of three) | `claude` | Risk view diversity |
| `neutral_debator` | risk_manager (one of three) | `codex` | Risk view diversity |
| `portfolio_manager` | portfolio_manager | `claude` | Final decision, deep think |

You can override any of these with a JSON config — see
`examples/all-claude.json` for the all-claude variant.

```json
{
  "agent_cli_mapping": {
    "fundamentals_analyst": "gemini",
    "portfolio_manager": "claude"
  },
  "deep_timeout": 900
}
```

…and pass `--config my-config.json` to `analyze`.

A typo in an agent name or CLI name fails fast at config load with a clear
`pydantic` validation error (no silent fallback by default). Set
`agent_cli_mapping_strict: false` only if you specifically want fallback.

## Architecture

```
                            ┌────────────────────────────┐
   user ──── CLI ──────────▶│   trading_cli/main.py      │
                            │   (Click entrypoint)       │
                            └─────────────┬──────────────┘
                                          │
                            ┌─────────────▼──────────────┐
                            │   TradingAgentsGraph       │  ← vendored, patched
                            │   (LangGraph)              │    with `provider="cli"` branch
                            └─────────────┬──────────────┘
                                          │
                            ┌─────────────▼──────────────┐
                            │  GraphSetup._llm_for(...)  │  ← reads agent_cli_mapping
                            └──┬─────────┬──────────┬────┘
                               │         │          │
                      ┌────────▼──┐  ┌───▼──────┐  ┌▼────────┐
                      │ ClaudeCLI │  │ CodexCLI │  │GeminiCLI│
                      │   LLM     │  │   LLM    │  │   LLM   │
                      └────┬──────┘  └────┬─────┘  └────┬────┘
                           │              │             │
                           ▼              ▼             ▼
                    CliInvoker.run    CliInvoker.run  CliInvoker.run
                       (subprocess +  retry+jitter + circuit-breaker + JSONL log)
```

Each CLI wrapper is a `langchain_core.language_models.chat_models.BaseChatModel`
subclass. `CliInvoker` is the foundation: every subprocess call goes through
it so Windows-specific kwargs (`CREATE_NO_WINDOW`, `CREATE_NEW_PROCESS_GROUP`,
`encoding="utf-8"`), retry policy with 15% jitter, output sanitization (BOM,
ANSI, `<think>`, Unicode spinners), and per-PID structured logging are
applied uniformly.

### Tool calling: a deliberate v1 limitation

Upstream agents call `chain = prompt | llm.bind_tools(tools)`. Our
`bind_tools` is a no-op stub returning `self` — the LangGraph chain
construction succeeds but the wrappers don't actually inject tool schemas
or parse tool_call responses. Effects:

- **Analysts** (fundamentals, market, news, social_media) emit free-text
  reports about TSM rather than calling yfinance/Alpha Vantage. In our
  test run, claude correctly noticed it lacked tool access and refused
  to hallucinate financial data — instead writing meta-analysis about
  the wiring. This is the responsible LLM behaviour the disclaimer warns
  users to expect.
- **Manager / Trader / PM** decline structured-output (we override
  `with_structured_output` to `raise NotImplementedError`) so the upstream's
  graceful-fallback path uses free-text invocation. This avoids the
  "double LLM call" pattern where structured invocation fails silently.

Future v2 work: real tool-calling via a ReAct-style wrapper that injects
tool descriptions into the prompt and parses model text output into
`ToolCall` objects.

## Troubleshooting

### Windows encoding glitches

If you see `UnicodeEncodeError: 'cp950' codec can't encode character '⚠'`
on startup, your console is using a non-UTF-8 codepage. We force `sys.stdout`
to UTF-8 via `sys.stdout.reconfigure(...)` in `trading_cli/main.py`, but if
you're piping output through other processes, try:

```powershell
chcp 65001
$env:PYTHONIOENCODING = "utf-8"
trading-cli analyze ...
```

### `claude` / `codex` / `gemini` not found

`trading-cli doctor` prints exactly where it looked. Common locations:

- `claude` → `%USERPROFILE%\.local\bin\claude.cmd` or `%APPDATA%\npm\claude.cmd`
- `codex` → `%APPDATA%\npm\codex.cmd`
- `gemini` → `%APPDATA%\npm\gemini.cmd`

Make sure that directory is on `PATH`.

### A single agent times out

The default per-CLI timeout is 600s (deep) / 180s (quick). Override in your
config:

```json
{
  "deep_timeout": 1200,
  "quick_timeout": 300
}
```

In our verified run, claude calls took 48-136 seconds each.

### A CLI keeps failing — circuit breaker tripped

After 3 consecutive failures on the same CLI, the circuit opens for 120s and
subsequent calls fail fast with `CliUnavailableError`. The breaker is per-CLI
and resets on first success. If you see this repeatedly:

- Check authentication: each CLI has its own login command.
- Check rate limits — claude/codex/gemini all have free-tier quotas.
- Try a different CLI for that agent via `--config`.

### Auth failures are not retried

Per the error taxonomy, auth-class errors (stderr matches `unauthorized`,
`401`, `credential`, `please login`, etc.) fail fast — no exponential backoff.
Re-run `claude /login` (or `codex login` / re-auth `gemini`).

### Wall-clock too long

Each agent in series. With our default mixed mapping, expect 30-45 min per
ticker at `--depth quick`. To speed up:

1. Use `examples/all-claude.json` (claude is ~5× faster than gemini in our tests).
2. Reduce `quick_timeout` to fail fast on hung calls.
3. Bypass agents you don't need by setting `agent_cli_mapping_strict: false`
   and omitting the entry.

## Limitations

- **No real tool calling** — `bind_tools` is a no-op stub (see Architecture
  above). Analysts can't fetch yfinance data; they emit meta-analysis instead.
- **No structured output** — `with_structured_output` raises by design so the
  upstream falls back to free-text. This is intentional (cuts double-call
  pattern) but means the PM's "Overweight/BUY/HOLD/SELL" rating comes from
  free-text parsing, not a typed Pydantic model.
- **Per-PID logging** trades global ordering for write robustness on Windows.
  For postmortem, run `python -m tradingagents_cli.llm.merge_logs` to rebuild
  a single timeline.
- **No real-money execution.** This codebase has zero broker integration.
  PM output is post-validated to flag actionable trade language patterns
  (e.g. `buy 500 shares immediately`); when matched, the report gets a
  `⚠️ VALIDATION` banner and exit code 1.
- **Vendored upstream may drift.** `tradingagents_cli/UPSTREAM.md` records the
  pinned upstream commit. The `tests/test_upstream_topology.py` test pins the
  agent-name set so additions/removals upstream surface immediately when you
  bump the vendored copy.
- **Codex on native Windows** is upstream-flagged as experimental. If you hit
  issues, run codex under WSL or remap codex-bound agents.

## Out of scope

Per spec §4.4 — explicitly NOT built:

- Real order execution (and never will be — see `validate_pm_output`).
- Backtesting harness (future work).
- Web UI.
- New agent types beyond what TradingAgents already defines.
- Auto-installer for the three CLIs (assume they're installed and authenticated).

## Testing

```powershell
pytest                       # full suite
pytest -m 'not integration'  # skip the .cmd-shim integration tests
pytest --cov                 # with coverage (≥90% required, currently 93.3%)
```

Current state: **479 tests pass, 93.3% total coverage** (plus 1 skipped
wheel-build test that runs only when `build`/`hatchling` is installed).
New coverage areas: prompt loading + placeholder validation, artifact
naming and collision safety, result/manifest JSON schemas, HTML
sanitization of untrusted LLM output, PDF backend success/failure,
partial-export recovery, manifest-based TUI discovery, and Unicode
Windows paths.

- trading-cli: 113 tests, `cli_llm.py` at 97% (spec required ≥90%)
- trading-desk: 47 tests, including Textual `App.run_test()` smoke tests,
  cross-thread process-tree-kill verification with psutil, partial-JSON
  recovery in the log tailer, and concurrent watchlist-write serialization.

The integration tests use a cross-platform `tests/fixtures/fake_cli.py` driven
by `.cmd` shims in `tests/fixtures/bin/`. They exercise the full subprocess
pipeline without burning real LLM tokens.

## License

This project is Apache-2.0 (matching upstream TradingAgents).

## Attribution

- **TradingAgents** — agent architecture, LangGraph topology, prompt patterns:
  <https://github.com/TauricResearch/TradingAgents> (Apache-2.0).
  Vendored at the commit hash recorded in `tradingagents_cli/UPSTREAM.md`.
- **claude-octopus** — role-based dispatch philosophy that motivated this
  CLI-multiplexing approach: <https://github.com/nyldn/claude-octopus> (MIT).
