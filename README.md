# Trading Desk — Multi-Agent Trading Research CLI

> ⚠️  **Research only — not financial advice.**
> This tool generates trading research using LLM agents. LLM analyses can be confidently wrong, miss key information, or hallucinate citations. Verify every claim against primary sources before any real-money decision. The authors accept no liability for losses.
>
> ⚠️ **僅供研究參考,並非投資建議。**
> 本工具由多個 LLM 代理人產生交易研究內容,LLM 分析可能信心十足卻完全錯誤、遺漏關鍵資訊,或捏造引用來源。在做任何真實資金決策前,請務必透過原始資料來源驗證每一項論點。作者對任何損失概不負責。

Run a 12-agent stock research pipeline — analysts, bull/bear researchers, a trader, three risk debators, and a portfolio manager — from your terminal, and get a markdown/HTML/PDF research report ending in a structured rating.

Two ways to bring your own AI:

- **CLI subscriptions** — dispatch each agent to the `claude`, `codex`, or `gemini` CLI you're already logged into. No API keys.
- **API keys** — call OpenAI, Anthropic, Google, Ollama, OpenRouter, xAI, DeepSeek, Qwen, GLM, or Azure directly.

Built on the agent architecture of [TradingAgents](https://github.com/TauricResearch/TradingAgents) (Apache-2.0) and the role-based CLI dispatch pattern of [claude-octopus](https://github.com/nyldn/claude-octopus) (MIT). Verified end-to-end on Windows 11; pure Python, works on macOS/Linux too.

## Requirements

- Python 3.10+
- **One** of the following:
  - a provider CLI installed and logged in (`claude`, `codex`, or `gemini`), **or**
  - an API key for any supported provider (plus `pip install -e ".[api]"`), **or**
  - a local [Ollama](https://ollama.com) server (no key needed).

## Install

```powershell
gh repo clone frefrechiu/trading-desk     # or: git clone https://github.com/frefrechiu/trading-desk.git
cd trading-desk
pip install -e .
```

Optional extras:

```powershell
pip install -e ".[api]"   # API-mode SDKs (langchain-openai / anthropic / google-genai)
pip install -e ".[pdf]"   # weasyprint PDF backend (needs GTK on Windows; otherwise local Chrome/Edge is used)
pip install -e ".[dev]"   # pytest, ruff, coverage tooling
```

## Quickstart

```powershell
trading-cli setup                            # pick your AI provider (~2 minutes)
trading-cli analyze NVDA --date 2026-07-03   # run the 12-agent research pipeline
trading-desk                                 # or drive everything from the TUI dashboard
```

If you run `analyze` in an interactive terminal with no saved setup, the wizard is offered automatically.

## The setup wizard

`trading-cli setup` asks one question first:

```
Welcome — let's set up your AI provider. (~2 minutes)
  1. CLI subscriptions — use the claude/codex/gemini apps you're logged into (no API keys)
  2. API keys — direct API access (pay-per-token)
How will you connect? (1, 2):
```

### Path 1 — CLI subscriptions (`L` = login)

The wizard probes each CLI (installed? logged in? responding?) with a real one-prompt canary and shows a live status table:

```
Provider CLIs
┌───┬────────┬─────────────────────────────────────────────┐
│ # │ CLI    │ Status                                      │
├───┼────────┼─────────────────────────────────────────────┤
│ 1 │ claude │ logged in & responding                      │
│ 2 │ codex  │ not logged in — enter L 2 to log in         │
│ 3 │ gemini │ not installed — npm install -g @google/...  │
└───┴────────┴─────────────────────────────────────────────┘
Pick your provider [1-3], 'L <n>' to log in, R to refresh, Q to quit:
```

`L <n>` launches the real login flow right there (`claude /login`, `codex login`, or gemini's OAuth), waits for it, and re-probes. Pick a number to select, `R` to refresh, `Q` to quit. An optional Advanced step lets you choose separate quick-think and deep-think CLIs.

### Path 2 — API keys

Pick a provider (curated menu: OpenAI, Anthropic, Google, Ollama, OpenRouter — plus More…: xAI, DeepSeek, Qwen, GLM, Azure), paste your key into a masked prompt, and accept the suggested models or pick your own. Keys go into `~/.tradingagents/credentials.env` (never into the config JSON, never into shell flags), and the wizard makes one tiny live call to confirm everything works before saving.

Nothing is written to disk until you confirm the final summary; `Q`/Ctrl-C anywhere exits with "Setup cancelled — nothing was changed."

### Scripting it (CI / non-interactive)

```powershell
# CLI mode: everything on claude (one canary call verifies it)
trading-cli setup --mode cli --provider claude --yes

# quick-think on codex, deep-think on claude
trading-cli setup --mode cli --provider claude --quick-model codex --deep-model claude --yes

# API mode with catalog default models — key must already be in the environment
$env:ANTHROPIC_API_KEY = "sk-ant-..."
trading-cli setup --mode api --provider anthropic --yes

# read the key from a differently named env var (stored under the canonical name)
trading-cli setup --mode api --provider openai --api-key-env MY_OPENAI_KEY --yes

# local Ollama: no key needed
trading-cli setup --mode api --provider ollama --base-url http://localhost:11434/v1 --yes

# providers without a model catalog need explicit models
trading-cli setup --mode api --provider openrouter --quick-model "deepseek/deepseek-chat" --deep-model "anthropic/claude-opus-4-6" --yes

# skip the live validation call (e.g. air-gapped CI)
trading-cli setup --mode api --provider google --yes --no-verify
```

API key values are **never** accepted as command-line flags — set the env var and (optionally) point at it with `--api-key-env`.

### Provider reference

| Provider | Key env var | Default quick / deep model |
|---|---|---|
| openai | `OPENAI_API_KEY` | gpt-5.4-mini / gpt-5.4 |
| anthropic | `ANTHROPIC_API_KEY` | claude-sonnet-4-6 / claude-opus-4-6 |
| google | `GOOGLE_API_KEY` | gemini-3-flash-preview / gemini-3.1-pro-preview |
| ollama | *(none)* | qwen3:latest / glm-4.7-flash:latest |
| openrouter | `OPENROUTER_API_KEY` | *(choose your own)* |
| xai | `XAI_API_KEY` | grok-4-1-fast-non-reasoning / grok-4-0709 |
| deepseek | `DEEPSEEK_API_KEY` | deepseek-v4-flash / deepseek-v4-pro |
| qwen | `DASHSCOPE_API_KEY` | qwen3.5-flash / qwen3.6-plus |
| glm | `ZHIPU_API_KEY` | glm-4.7 / glm-5.1 |
| azure | `AZURE_OPENAI_API_KEY` (+ endpoint & api version) | *(choose your own)* |

## Usage

### `trading-cli analyze TICKER --date YYYY-MM-DD`

Runs the full multi-agent pipeline and writes a report. Tickers like `TSM`, `NVDA`, `BRK.A`, `2330.TW` all work.

```powershell
trading-cli analyze TSM --date 2026-05-06 --depth quick
trading-cli analyze NVDA --date 2026-07-03                          # standard depth
trading-cli analyze AMD --date 2026-07-03 --formats md,json         # skip HTML/PDF
trading-cli analyze MU  --date 2026-07-03 --config examples/all-claude.json
```

Options you'll actually use:

| Option | Default | What it does |
|---|---|---|
| `--depth quick\|standard\|deep` | `standard` | Debate rounds: 0 / 1 / 3 — quick is much faster |
| `--formats md,html,pdf,json` | all four | Which artifacts to write (PDF is skipped gracefully if no backend exists) |
| `--config PATH` | — | JSON overlay on top of your saved setup |
| `--fallback-cli claude\|codex\|gemini` | auto | Where to remap agents whose provider fails the preflight canary. Without it the first healthy CLI is auto-selected — remaps are always announced loudly, never silent |
| `--strict-providers` | off | Abort instead of remapping when a provider fails preflight |
| `--no-preflight` | preflight on | Skip the pre-run canary check |
| `--no-user-config` | off | Ignore the saved setup; built-in defaults + `--config` only |
| `--output PATH` | — | Legacy single-file mode: writes only one markdown report at PATH |

Every run gets a collision-safe run ID and produces:

```
reports/
  {TICKER}_{DATE}_{RUN_ID}.md          # human-readable markdown report
outputs/
  {TICKER}_{DATE}_{RUN_ID}/
    report.html  report.pdf  result.json  manifest.json
```

### `trading-cli doctor`

Health check: are the provider CLIs reachable, are `logs/`/`outputs/` writable, which PDF backends exist. Add `--canary` to send one real prompt to every provider in your active config (catches auth/eligibility problems before an expensive run).

### `trading-cli config show`

Prints the **built-in default configuration** as JSON (note: not your saved setup — see `~/.tradingagents/config.json` for that).

### `trading-desk` — the TUI dashboard

```powershell
trading-desk                     # persistent watchlist, history browser, live runner, report viewer
trading-desk --depth standard    # default depth for runs started from the TUI
trading-desk --config examples/fallback-claude.json
```

Both interfaces share the same saved setup, config, logs, and outputs.

## Configuration

Precedence (later wins): **built-in defaults → saved setup (`~/.tradingagents/config.json`) → `--config PATH` → command-line flags.**

| File | Purpose |
|---|---|
| `~/.tradingagents/config.json` | Your saved setup (provider, models, agent mapping) — no secrets, safe to edit by hand; wizard re-runs merge over it |
| `~/.tradingagents/credentials.env` | `KEY=VALUE` lines written by the wizard. Loaded at startup to fill environment **gaps** — a real env var always wins |

Set `TRADINGAGENTS_HOME` to relocate both files (useful for CI and testing).

### Per-agent mapping (power users)

In CLI mode the config maps each of the 12 agents to a CLI. The default splits synthesis-heavy roles (fundamentals analyst, bull researcher, research manager, trader, conservative debator, portfolio manager) to `claude` and long-context/numeric roles (market/news/social analysts, bear researcher, aggressive & neutral debators) to `codex`. Edit `agent_cli_mapping` in your config JSON to change any of it — see `examples/all-claude.json` and `examples/fallback-claude.json` for ready-made variants.

## Troubleshooting

- **"No API key found"** — export the provider's env var (table above) or re-run `trading-cli setup`. Key values are never taken as flags.
- **API mode says "sdk missing"** — `pip install -e ".[api]"`.
- **A provider fails the preflight canary** — the run auto-remaps its agents to the first healthy CLI and says so loudly; use `--fallback-cli` to choose the target or `--strict-providers` to abort instead. `trading-cli doctor --canary` shows exactly which provider is broken.
- **`doctor` exits 1 even though your API-mode setup works** — its CLI table always probes all three provider CLIs; a missing CLI fails the exit code but does not affect API-mode runs.
- **Codex on native Windows** is documented as experimental by OpenAI. If you hit auth or subprocess issues, run under WSL or remap codex agents to another provider.
- **Gemini CLI note:** Google retired the individual-account Gemini CLI (Antigravity migration). It's no longer in the defaults but remains fully supported via config for accounts that still have access.
- **PDF export** is attempted by default and skipped gracefully when no backend exists. Install the `pdf` extra or any local Chrome/Edge to enable it.

## Development

```powershell
pip install -e ".[dev]"
python -m pytest          # 638 tests, coverage gate ≥ 90%
```

Run artifacts (`outputs/`, `logs/`, `reports/`) are git-ignored.

## License & credits

Apache-2.0. Agent architecture adapted from [TradingAgents](https://github.com/TauricResearch/TradingAgents) (Apache-2.0); CLI dispatch pattern inspired by [claude-octopus](https://github.com/nyldn/claude-octopus) (MIT). See `NOTICE` for attribution.
