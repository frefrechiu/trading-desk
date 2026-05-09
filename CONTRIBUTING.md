# Contributing to Multi-Agent Trading Research CLI

Thanks for your interest! This is an experimental research prototype, so the
contribution bar is "make it work better and stay honest about its limits"
rather than "ship features fast."

Before you start, please read:

- The [README](./README.md) — especially the **Limitations** section and the
  "Tool calling: a deliberate v1 limitation" note. Many feature requests
  ("can it call Alpha Vantage?", "can it return structured ratings?") are
  documented as intentional v1 gaps.
- The [Code of Conduct](./CODE_OF_CONDUCT.md).
- The [Security policy](./SECURITY.md) for reporting vulnerabilities.

## Quickstart

```bash
git clone https://github.com/frefrechiu/trading-desk.git
cd trading-desk
python -m venv .venv
# Windows:  .venv\Scripts\activate
# macOS/Linux:  source .venv/bin/activate
pip install -e .[dev]
pytest
```

`uv` users:

```bash
uv venv
uv pip install -e .[dev]
uv run pytest
```

## Local checks before opening a PR

```bash
ruff check .
ruff format --check .
pytest
```

CI runs the same matrix across Python 3.10/3.11/3.12 on Windows, Linux, and
macOS. If your change is platform-specific, please call that out in the PR.

## Pull request process

1. **Open an issue first** for any non-trivial change so we can discuss
   scope before code is written.
2. **One topic per PR.** Mixed concerns slow review.
3. **Tests required for behavior changes.** The repo's coverage target is
   90% (see `pyproject.toml`); please don't lower it without discussion.
4. **Follow the existing style.** `ruff` is the source of truth for lint
   and format; configuration is in `pyproject.toml`.
5. **Update docs.** README/CONTRIBUTING/CODE_OF_CONDUCT/SECURITY are the
   source of truth — keep them in sync with code changes.
6. **Conventional commit messages**, e.g. `feat: add bull/bear debate
   timeout config` or `fix(desk): handle CRLF in log tail`.

## Vendored upstream — please be careful

`tradingagents_cli/agents/`, `tradingagents_cli/dataflows/`,
`tradingagents_cli/llm_clients/`, and most of `tradingagents_cli/graph/` are
bit-exact imports from
[TauricResearch/TradingAgents](https://github.com/TauricResearch/TradingAgents).
The pinned commit and our list of intentional modifications live in
[`tradingagents_cli/UPSTREAM.md`](./tradingagents_cli/UPSTREAM.md).

If you find yourself editing files in those directories, please:

1. Confirm the change is necessary here (vs. upstream).
2. Add a note to `UPSTREAM.md`.
3. Consider opening the same change upstream first.

## Reporting bugs

Use the issue templates in `.github/ISSUE_TEMPLATE/`:

- **Bug report** — please include OS, Python version, the CLI you used
  (`claude` / `codex` / `gemini`), and the smallest `trading-cli analyze ...`
  invocation that reproduces.
- **Feature request** — clarify whether it's a "fix the v1 gap" request
  (real tool calling, structured output) or a new capability.

For security issues, use [GitHub Private Vulnerability Reporting](https://github.com/frefrechiu/trading-desk/security/advisories/new)
instead — see [SECURITY.md](./SECURITY.md).

## Licensing of contributions

By submitting a contribution, you agree it is licensed under the same
[Apache License 2.0](./LICENSE) as the project. No CLA is required.
