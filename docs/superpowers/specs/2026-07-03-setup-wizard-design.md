# Setup Wizard — Design

- **Date:** 2026-07-03
- **Status:** Approved (goal-directed session; the five scoping decisions below were answered interactively by the user, remaining detail approved under the standing /goal directive)
- **Goal (user's words):** "user friendly easy to set up people can choose what ai model to use whether cli or api with l stands for login"

## 1. Problem

Setting up the tool today is manual and undocumented-by-experience: users must
install and log into three provider CLIs, know that API mode exists at all
(`llm_provider` + model names + env-var keys), and pass a hand-written JSON via
`--config` on every invocation. There is no persistent user configuration, no
guided provider/model choice, and no way to see whether a provider is actually
ready (installed, logged in, key present) before a 15-minute run fails.

Existing building blocks (all unused for onboarding):

- `tradingagents_cli/llm_clients/model_catalog.py` — curated quick/deep model
  menus per API provider (currently only used for validation warnings).
- `trading_cli/doctor.py` — `health_check` (CLI installed/launchable) and
  `canary_check` (end-to-end auth/eligibility probe) per provider CLI.
- API clients for openai, xai, deepseek, qwen, glm, ollama, openrouter,
  anthropic, google, azure (`llm_clients/factory.py`), keyed via env vars.
- The graph supports both modes: `llm_provider == "cli"` (per-agent CLI
  registry) and API mode (`create_llm_client` with quick/deep model names).

## 2. User decisions (interactive scoping)

| Decision | Choice |
|---|---|
| Entry point | `trading-cli setup` command PLUS a first-run offer when `analyze` starts with no saved config in an interactive terminal |
| Granularity | Simple path (one provider → sensible quick/deep autofill) + optional Advanced step (quick/deep chosen separately); 12-agent mapping stays a JSON power-user feature |
| API key storage | Git-ignored env file written by the wizard; config JSON never holds secrets |
| "L = login" | Provider list shows live status; pressing `L <n>` launches the real login flow (`claude /login`, `codex login`, `gemini` OAuth) in the terminal, waits, re-verifies via canary |
| API provider menu | Curated front page (OpenAI, Anthropic, Google, Ollama, OpenRouter) + "More…" (xAI, DeepSeek, Qwen, GLM, Azure) |
| Wizard technology | Plain-terminal click + rich (existing deps), plus non-interactive flags for scripting |

## 3. Goals

- A newcomer reaches a validated, persistent working setup in ~2 minutes
  without reading the README.
- Both connection modes are first-class: CLI subscriptions (no keys) and API
  keys (pay-per-token).
- Provider readiness is visible before committing: installed / logged in /
  responding / key present.
- Setup persists: after the wizard, plain `trading-cli analyze TICKER --date D`
  and `trading-desk` use the saved choices with no flags.
- Scripts/CI can do the same setup non-interactively via flags.

## 4. Non-goals / out of scope

- Mixing CLI and API providers in one run, or two API providers in one run —
  the engine binds one mode (and in API mode one provider) per run today.
  Advanced choice happens within the selected mode.
- Per-agent mapping UI. The wizard writes a coherent mapping (see §6.3);
  editing individual agents stays a `--config` JSON feature.
- A Textual TUI settings screen.
- Changing provider SDKs or adding new providers.
- OS-keychain storage (env file chosen; keychain possible later).

## 5. UX specification

### 5.1 Entry points

- `trading-cli setup` — the wizard.
- First-run offer: when `analyze` runs with (a) no user config file present,
  (b) no `--config` flag, and (c) `sys.stdin.isatty() and sys.stdout.isatty()`,
  print `No saved setup found — run setup now? [Y/n]`. Accepting runs the
  wizard, then continues the analyze run with the new config. Declining (or
  any non-TTY/scripted context) proceeds with built-in defaults exactly as
  today. The offer never appears once a user config exists.
- Non-interactive: `trading-cli setup --mode {cli|api} --provider NAME
  [--quick-model M] [--deep-model M] [--api-key-env VAR] [--base-url URL]
  [--yes]` performs the same work without prompts (key VALUE is never a flag —
  scripts set the env var or write the env file themselves; `--api-key-env`
  records which variable to read). Missing required flags in a non-TTY
  context exit 2 with usage guidance.

### 5.2 Wizard flow (interactive)

1. **Welcome + mode:** "How will you connect? 1) CLI subscriptions — use the
   claude / codex / gemini apps you're already logged into (no API keys)
   2) API keys — direct API access (pay-per-token)".
2. **CLI path:** rich status table, one row per CLI:
   `claude  ✓ installed   ✓ logged in & responding`
   `codex   ✓ installed   ✗ not logged in`
   `gemini  ✗ not installed — npm install -g @google/gemini-cli`
   Detection: `health_check` (installed/launchable) then `canary_check`
   (responding); a canary failure whose detail matches the auth keyword
   classes renders "not logged in", other failures render "not responding
   (<short detail>)". Inputs: `1-3` select main provider (only selectable
   when responding), `L <n>` launch that provider's login command
   interactively (inherited stdio, no capture), then re-canary and redraw,
   `R` re-probe all, `Q` abort.
   Login commands: `claude /login`; `codex login`; `gemini` (OAuth on first
   interactive launch).
3. **API path:** provider menu (curated + More…). Then:
   - Key entry, masked (`click.prompt(hide_input=True)`), for the provider's
     standard env var (e.g. `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`,
     `GOOGLE_API_KEY`, `OPENROUTER_API_KEY`, …; Azure also prompts endpoint +
     deployment; Ollama prompts base URL, default `http://localhost:11434/v1`,
     and needs no key).
   - If the key's env var is already set, offer to keep it.
   - Validation: if the provider's SDK imports, make one tiny live call
     ("Reply with the single word OK.") and show pass/fail; on failure offer
     re-enter / keep anyway / abort. If the SDK is missing, store the key,
     skip the live check, and print the install hint
     `pip install "trading-cli[api]"` (§6.5) with a note that `trading-cli
     doctor` re-validates later.
   - Models: quick + deep pre-filled with the catalog's first entry for the
     provider; shown for confirmation.
4. **Advanced? [y/N]:** CLI mode → choose quick-think and deep-think CLIs
   separately (both must be responding). API mode → pick quick and deep
   models from the provider's catalog lists (free-text entry allowed with a
   warning when not in the catalog).
5. **Summary + verify + save:** summary table of every choice; final
   verification (CLI mode: canary the chosen CLIs; API mode: the live call
   from step 3 counts, or is re-run if models changed); on confirm, write
   config + env file atomically; print
   `Saved to <path>. Try: trading-cli analyze NVDA --date 2026-07-03`.
   Ctrl-C or `Q` at ANY point exits without writing anything.

## 6. Technical design

### 6.1 Files

| File | Change | Responsibility |
|---|---|---|
| `trading_cli/setup/__init__.py` | create | package marker, public `run_wizard`, `run_noninteractive` |
| `trading_cli/setup/probes.py` | create | provider readiness: `ProviderStatus` dataclass; `probe_clis()` (health+canary, auth-vs-other classification); `probe_api_key(provider)` (env var present? SDK importable?); `LOGIN_COMMANDS` table |
| `trading_cli/setup/store.py` | create | user-config + env-file persistence: paths from `TRADINGAGENTS_HOME` (default `~/.tradingagents`); `load_user_config()`, `write_user_config(dict)`, `load_env_file()` (sets only unset vars), `write_env_entry(var, value)`; atomic writes via `trading_cli/exporters/fsio.atomic_write_text`; env-file parser is stdlib (KEY=VALUE, `#` comments) |
| `trading_cli/setup/wizard.py` | create | the interactive flow (§5.2) and the flag-driven path; builds the config dict (§6.3); rich rendering |
| `trading_cli/main.py` | modify | `setup` command registration; `cli()` group loads the env file at startup; `_load_config` gains the user-config layer + `--no-user-config` flag on `analyze`; first-run offer in `analyze` |
| `tradingagents_cli/llm_clients/model_catalog.py` | reuse | menu source (top entry = simple-mode autofill) |
| `pyproject.toml` | modify | new optional extra `api` (§6.5) |
| `README.md` | modify | Quickstart rewritten around `trading-cli setup` |

### 6.2 Config precedence

`DEFAULT_CONFIG` < user config (`$TRADINGAGENTS_HOME/config.json`) < `--config PATH` < CLI flags.
`--no-user-config` skips the user-config layer (reproducibility/scripts/tests).
The user config is plain JSON containing only non-secret keys; unknown keys
are preserved on rewrite. `_load_config`'s existing `AppConfig` validation
runs on the merged result, so a hand-edited broken user config fails fast
with the existing clear error.

### 6.3 What the wizard writes

CLI mode, simple: `llm_provider: "cli"`, `quick_think_cli` = `deep_think_cli`
= chosen CLI, `agent_cli_mapping` = all 12 agents → chosen CLI.
CLI mode, advanced: `quick_think_cli`/`deep_think_cli` as chosen;
`agent_cli_mapping` = research_manager + portfolio_manager → deep CLI, the
other 10 → quick CLI.
API mode: `llm_provider: "<provider>"`, `quick_think_llm`/`deep_think_llm` =
chosen models, `backend_url` when the provider needs one (Ollama, custom).
Keys: env file line `<PROVIDER_ENV_VAR>=<value>` (never in JSON).

### 6.4 Env file

`$TRADINGAGENTS_HOME/credentials.env`. Loaded by `trading_cli.main.cli()` and
`trading_desk` startup before anything reads `os.environ`; a variable already
present in the real environment always wins (the file only fills gaps).
Written with best-effort restrictive permissions (`0o600` where the OS
honors it). Parser and writer are stdlib — no python-dotenv dependency.

### 6.5 Optional `api` extra

`pyproject.toml` gains
`api = ["langchain-openai>=0.2", "langchain-anthropic>=0.2", "langchain-google-genai>=2.0"]`.
The wizard's live key validation and API-mode runs require it; the wizard
detects missing SDKs (lazy import, as `factory.py` already does) and prints
the exact `pip install "trading-cli[api]"` hint instead of failing.

### 6.6 Error handling

- All wizard I/O failures re-prompt with the error shown; three strikes on
  the same prompt offers abort.
- Login subprocess failures (non-zero exit) show the exit code and keep the
  status table view (user can retry `L` or pick another provider).
- Nothing is written until the final confirm; Ctrl-C (KeyboardInterrupt) at
  any prompt exits with "Setup cancelled — nothing was changed." and exit
  code 1.
- Non-TTY `setup` without sufficient flags: exit 2 with usage guidance.
- A corrupt existing user config: `setup` offers to back it up
  (`config.json.bak`) and start fresh; `analyze` keeps failing fast with the
  existing validation error (unchanged behavior).

### 6.7 First-run offer rules

Offered only when ALL hold: no `$TRADINGAGENTS_HOME/config.json`, no
`--config`, no `--no-user-config`, stdin AND stdout are TTYs, and the command
is `analyze`. Declining is remembered for the process only (the offer simply
reappears next interactive run until a config exists or the user runs
`setup` / creates the file).

## 7. Testing

- Autouse fixture (tests/conftest.py) sets `TRADINGAGENTS_HOME` to a tmp dir —
  isolates every test from the developer's real config AND protects existing
  tests from accidentally loading one.
- store: round-trip config read/write, env-file parse/write (comments, blank
  lines, CRLF), precedence merge order incl. `--no-user-config`, atomic-write
  behavior, unknown-key preservation.
- probes: fake-CLI harness (existing `tests/fixtures/bin` shims) drives
  installed/not-installed/auth-failed/responding classifications; API probe
  with env var set/unset and SDK importable/missing (monkeypatched import).
- wizard: `CliRunner(input=...)` drives the interactive happy paths (CLI
  simple, CLI advanced, API simple with mocked validation, L-login path with
  a mocked subprocess + re-probe), abort paths (Q, Ctrl-C simulated via
  KeyboardInterrupt) asserting nothing was written.
- non-interactive: flag path e2e writes the same config as the equivalent
  interactive run; missing-flag error path exits 2.
- first-run offer: TTY-mocked analyze run with no config shows the offer;
  non-TTY and config-present runs do not; `--no-user-config` bypasses.
- Full suite stays green with coverage ≥ 90 (pyproject gate).

## 8. Decision log

| Decision | Choice | Alternatives considered |
|---|---|---|
| Entry | command + TTY-gated first-run offer, persistent user config | command-only; TUI settings screen |
| Granularity | simple (one provider) + advanced (quick/deep); per-agent stays JSON | single choice; full 12-agent wizard |
| Secrets | wizard-written env file, env always wins, no secrets in JSON | OS keychain; instruct-only |
| Login | wizard launches real login flows, re-verifies via canary | print instructions only |
| Provider menu | curated 5 + More… (all 10 reachable) | big-3 only; flat 10 |
| Tech | click + rich terminal wizard + non-interactive flags | Textual TUI; flags-only |
| API SDKs | new optional `api` extra + lazy detection with install hint | hard dependency on 3 SDKs; no live validation |
| Key flags | `--api-key-env VAR` only — key values never appear in argv | `--api-key VALUE` (leaks via shell history/process list) |
| Plan refinements | wizard canary timeout 30s; openrouter/azure free-text models; --no-verify flag; re-run merges over existing config; buffered env writes at save time | 60s canary; catalog-only; always-verify; refuse when config exists; write-on-entry |
