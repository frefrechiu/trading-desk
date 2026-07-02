# Setup Wizard Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A `trading-cli setup` wizard (interactive + flag-driven) where users pick their AI provider — CLI subscriptions with `L`-to-login, or API keys stored in a wizard-written env file — persisted to a user config that every future run loads automatically.

**Architecture:** New `trading_cli/setup/` package with three focused modules: `store.py` (user config + credentials env file under `$TRADINGAGENTS_HOME`), `probes.py` (provider readiness via the existing doctor health/canary checks, login launching, API key/SDK probing), `wizard.py` (interactive flow + non-interactive builders). `main.py` grows a `setup` command, an env-file load in the `cli()` group, a user-config layer in `_load_config`, and a TTY-gated first-run offer in `analyze`.

**Tech Stack:** Python 3.10+, click, rich (both existing deps), pydantic (existing), stdlib env-file parsing (no python-dotenv). New optional extra `api` = langchain-openai / langchain-anthropic / langchain-google-genai.

**Spec:** `docs/superpowers/specs/2026-07-03-setup-wizard-design.md`

## Global Constraints

- Coverage: pyproject enforces `fail_under = 90`; full suite must stay green every task.
- `TRADINGAGENTS_HOME` env var overrides the home dir (default `~/.tradingagents`); config file is `config.json`, credentials file is `credentials.env`, inside that dir. Every test must run with `TRADINGAGENTS_HOME` pointed at a tmp dir (autouse fixture, Task 1) — never the developer's real home.
- Config precedence: `DEFAULT_CONFIG` < user config < `--config PATH` < CLI flags. `--no-user-config` (analyze) skips the user layer.
- Secrets NEVER go in config JSON or argv. The env file only fills `os.environ` gaps — a variable already set in the real environment always wins. Key values are entered via masked prompt or pre-set env vars; the only key-related flag is `--api-key-env VAR`.
- Provider CLIs are exactly `claude`, `codex`, `gemini`. Login commands: `claude /login`, `codex login`, `gemini` (OAuth on interactive launch). Interactive login launches must inherit stdio and must NOT use `RUN_KWARGS_BASE`/`_windows_creationflags()` (those pipe output and suppress the console window).
- API providers: openai, anthropic, google, ollama, openrouter (curated) + xai, deepseek, qwen, glm, azure (More…). Key env vars: OPENAI_API_KEY, ANTHROPIC_API_KEY, GOOGLE_API_KEY, none (ollama), OPENROUTER_API_KEY, XAI_API_KEY, DEEPSEEK_API_KEY, DASHSCOPE_API_KEY, ZHIPU_API_KEY, AZURE_OPENAI_API_KEY (+ AZURE_OPENAI_ENDPOINT, OPENAI_API_VERSION prompted too).
- Wizard writes NOTHING until the final confirm; Ctrl-C/`q` exits with "Setup cancelled — nothing was changed." and exit code 1.
- Commit format `<type>: <description>`, no attribution footer. Run tests as `python -m pytest <path> -v` from the repo root.

## Spec deviations locked in by this plan

1. **Wizard canary timeout is 30s** (not doctor's 60s) — keeps the status table responsive; `probe_cli(timeout_s=30.0)` parameter, callers may override.
2. **openrouter/azure have no model catalog** (`MODEL_OPTIONS` lacks them) — the wizard free-text-prompts models for those two providers even in simple mode, with a suggested placeholder.
3. **`--no-verify` flag on `setup`** (both modes) skips live validation — needed for CI writing configs on machines without providers.
4. **Re-running setup with an existing config** asks one overwrite confirm at save time and merges over the existing JSON (unknown keys preserved), rather than refusing.
5. **Spec §6.6 simplifications:** a corrupt existing config is automatically backed up to `config.json.bak` by `write_user_config` before the fresh write (no interactive offer needed); the "three strikes then offer abort" rule is replaced by `Q`/quit being accepted at every prompt (click re-prompts invalid input natively).
6. **Env-file entries are buffered:** API keys entered in the interactive wizard are collected in a local `pending_env: dict[str, str]` and written together immediately before `_save` — nothing touches disk if the user aborts at the summary (strict spec §6.6 conformance).

## File Structure

| File | Change | Responsibility |
|---|---|---|
| `trading_cli/setup/__init__.py` | create | re-exports `run_wizard`, `run_noninteractive` |
| `trading_cli/setup/store.py` | create | home paths, user-config read/write, env-file parse/load/write (Task 1) |
| `trading_cli/setup/probes.py` | create | `ProviderStatus`, CLI probing, login launching, API key/SDK tables + live validation (Task 2) |
| `trading_cli/setup/wizard.py` | create | config builders + non-interactive path (Task 3); interactive flow (Task 4) |
| `trading_cli/main.py` | modify | `setup` command (Task 3), env-file load + user-config layer + `--no-user-config` + first-run offer (Task 5) |
| `trading_desk/__main__.py` | modify | env-file load at startup (Task 6) |
| `tests/conftest.py` | modify | autouse `TRADINGAGENTS_HOME` isolation (Task 1) |
| `pyproject.toml`, `README.md` | modify | `api` extra; Quickstart rewrite (Task 6) |
| `tests/test_setup_store.py`, `tests/test_setup_probes.py`, `tests/test_setup_command.py`, `tests/test_setup_wizard.py`, `tests/test_user_config_layer.py` | create | per-task suites |

---

### Task 1: `store.py` — user config and credentials env file

**Files:**
- Create: `trading_cli/setup/__init__.py`, `trading_cli/setup/store.py`
- Modify: `tests/conftest.py` (autouse home isolation — add AFTER the existing `_fake_pdf_backend` fixture)
- Test: `tests/test_setup_store.py`

**Interfaces:**
- Produces (Tasks 3-6 rely on these exact names): `tradingagents_home() -> Path`, `user_config_path() -> Path`, `env_file_path() -> Path`, `load_user_config() -> dict | None` (None when missing; raises `json.JSONDecodeError` on corrupt), `write_user_config(cfg: dict) -> Path` (merges over existing JSON, unknown keys preserved), `parse_env_file(text: str) -> dict[str, str]`, `load_env_file() -> int` (setdefault semantics, returns count applied), `write_env_entry(var: str, value: str) -> Path` (replace-or-append, best-effort chmod 0600).

- [ ] **Step 1: Write the failing tests**

Create `tests/test_setup_store.py`:

```python
"""User config + credentials env file persistence (spec §6.2/§6.4)."""

import json
import os
from pathlib import Path

import pytest

from trading_cli.setup import store


class TestPaths:
    def test_home_honors_env_override(self, tmp_path, monkeypatch) -> None:
        monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path / "custom"))
        assert store.tradingagents_home() == tmp_path / "custom"
        assert store.user_config_path().name == "config.json"
        assert store.env_file_path().name == "credentials.env"

    def test_home_defaults_under_user_home(self, monkeypatch) -> None:
        monkeypatch.delenv("TRADINGAGENTS_HOME", raising=False)
        assert store.tradingagents_home() == Path.home() / ".tradingagents"


class TestUserConfig:
    def test_missing_config_returns_none(self) -> None:
        assert store.load_user_config() is None

    def test_roundtrip(self) -> None:
        path = store.write_user_config({"llm_provider": "cli", "quick_think_cli": "claude"})
        assert path == store.user_config_path()
        assert store.load_user_config() == {
            "llm_provider": "cli", "quick_think_cli": "claude",
        }

    def test_rewrite_preserves_unknown_keys(self) -> None:
        store.write_user_config({"llm_provider": "cli", "custom_note": "keep me"})
        store.write_user_config({"llm_provider": "anthropic"})
        cfg = store.load_user_config()
        assert cfg["llm_provider"] == "anthropic"
        assert cfg["custom_note"] == "keep me"

    def test_corrupt_config_raises_json_error(self) -> None:
        store.user_config_path().parent.mkdir(parents=True, exist_ok=True)
        store.user_config_path().write_text("{not json", encoding="utf-8")
        with pytest.raises(json.JSONDecodeError):
            store.load_user_config()

    def test_write_over_corrupt_config_backs_it_up(self) -> None:
        store.user_config_path().parent.mkdir(parents=True, exist_ok=True)
        store.user_config_path().write_text("{not json", encoding="utf-8")
        store.write_user_config({"llm_provider": "cli"})
        backup = store.user_config_path().with_suffix(".json.bak")
        assert backup.read_text(encoding="utf-8") == "{not json"
        assert store.load_user_config() == {"llm_provider": "cli"}


class TestEnvFile:
    def test_parse_skips_comments_blanks_and_handles_crlf(self) -> None:
        text = "# comment\r\n\r\nOPENAI_API_KEY=sk-test\r\nBROKEN LINE\nA=b=c\n"
        parsed = store.parse_env_file(text)
        assert parsed == {"OPENAI_API_KEY": "sk-test", "A": "b=c"}

    def test_load_env_file_fills_only_gaps(self, monkeypatch) -> None:
        store.write_env_entry("SETUPTEST_NEW", "from-file")
        store.write_env_entry("SETUPTEST_EXISTING", "from-file")
        monkeypatch.setenv("SETUPTEST_EXISTING", "from-env")
        monkeypatch.delenv("SETUPTEST_NEW", raising=False)
        applied = store.load_env_file()
        assert applied == 1
        assert os.environ["SETUPTEST_NEW"] == "from-file"
        assert os.environ["SETUPTEST_EXISTING"] == "from-env"

    def test_load_env_file_missing_is_zero(self) -> None:
        assert store.load_env_file() == 0

    def test_write_env_entry_replaces_existing_var(self) -> None:
        store.write_env_entry("ANTHROPIC_API_KEY", "old")
        store.write_env_entry("ANTHROPIC_API_KEY", "new")
        text = store.env_file_path().read_text(encoding="utf-8")
        assert text.count("ANTHROPIC_API_KEY=") == 1
        assert "ANTHROPIC_API_KEY=new" in text
        assert "old" not in text
```

Note: `test_load_env_file_fills_only_gaps` mutates `os.environ["SETUPTEST_NEW"]` directly (not via monkeypatch) — clean it up at the end of the test with `os.environ.pop("SETUPTEST_NEW", None)` to keep tests isolated.

- [ ] **Step 2: Add the autouse isolation fixture**

In `tests/conftest.py`, after the `_fake_pdf_backend` fixture, add:

```python
@pytest.fixture(autouse=True)
def _isolated_tradingagents_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Point $TRADINGAGENTS_HOME at a tmp dir for every test.

    Protects the suite from a developer's real ~/.tradingagents/config.json
    (which would silently change defaults under test) and protects the
    developer's real config from tests that write setup files.
    """
    home = tmp_path / "tradingagents-home"
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(home))
    return home
```

(`Path` is already imported in conftest.py.)

- [ ] **Step 3: Run tests to verify failure**

Run: `python -m pytest tests/test_setup_store.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'trading_cli.setup'`.

- [ ] **Step 4: Implement**

Create `trading_cli/setup/__init__.py`:

```python
"""Interactive and non-interactive first-run setup for trading-cli."""
```

Create `trading_cli/setup/store.py`:

```python
"""User-level setup persistence: config.json + credentials.env.

Both live under ``$TRADINGAGENTS_HOME`` (default ``~/.tradingagents``, the
same home dir the engine already uses for logs/cache/memory). The config
holds only non-secret keys; secrets go in ``credentials.env``, which fills
``os.environ`` gaps at startup — a variable already set in the real
environment always wins.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from trading_cli.exporters.fsio import atomic_write_text


def tradingagents_home() -> Path:
    """Resolve the settings home, honoring the TRADINGAGENTS_HOME override."""
    override = os.environ.get("TRADINGAGENTS_HOME")
    return Path(override) if override else Path.home() / ".tradingagents"


def user_config_path() -> Path:
    return tradingagents_home() / "config.json"


def env_file_path() -> Path:
    return tradingagents_home() / "credentials.env"


def load_user_config() -> dict | None:
    """Read the user config, or None when no setup has been saved.

    Raises json.JSONDecodeError on a corrupt file — callers decide whether
    to fail fast (analyze) or offer a fresh start (setup wizard).
    """
    path = user_config_path()
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def write_user_config(cfg: dict) -> Path:
    """Merge ``cfg`` over any existing user config and write atomically.

    Merging (not replacing) preserves keys the wizard doesn't manage —
    hand-added power-user settings survive a re-run.
    """
    path = user_config_path()
    try:
        existing = load_user_config() or {}
    except json.JSONDecodeError:
        # Corrupt file: keep the evidence, start fresh (spec §6.6).
        backup = path.with_suffix(".json.bak")
        backup.write_bytes(path.read_bytes())
        existing = {}
    merged = {**existing, **cfg}
    atomic_write_text(path, json.dumps(merged, indent=2) + "\n")
    return path


def parse_env_file(text: str) -> dict[str, str]:
    """Parse KEY=VALUE lines; '#' comments, blanks, and CRLF tolerated."""
    entries: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        var, _, value = line.partition("=")
        var = var.strip()
        if var and " " not in var:
            entries[var] = value.strip()
    return entries


def load_env_file() -> int:
    """Apply credentials.env to os.environ (gaps only). Returns count applied."""
    path = env_file_path()
    if not path.exists():
        return 0
    applied = 0
    for var, value in parse_env_file(path.read_text(encoding="utf-8")).items():
        if var not in os.environ:
            os.environ[var] = value
            applied += 1
    return applied


def write_env_entry(var: str, value: str) -> Path:
    """Set ``var`` in credentials.env (replace existing line or append)."""
    path = env_file_path()
    entries: dict[str, str] = {}
    if path.exists():
        entries = parse_env_file(path.read_text(encoding="utf-8"))
    entries[var] = value
    body = "\n".join(f"{k}={v}" for k, v in entries.items()) + "\n"
    atomic_write_text(path, body)
    try:
        os.chmod(path, 0o600)  # best-effort; not enforced by Windows ACLs
    except OSError:
        pass
    return path
```

- [ ] **Step 5: Run tests to verify pass, then the full suite**

Run: `python -m pytest tests/test_setup_store.py -v` → PASS.
Run: `python -m pytest` → all green (the new autouse fixture only sets an env var no existing code reads yet).

- [ ] **Step 6: Commit**

```bash
git add trading_cli/setup tests/test_setup_store.py tests/conftest.py
git commit -m "feat: setup store - user config and credentials env file under TRADINGAGENTS_HOME"
```

---

### Task 2: `probes.py` — provider readiness, login launching, API tables

**Files:**
- Create: `trading_cli/setup/probes.py`
- Test: `tests/test_setup_probes.py`

**Interfaces:**
- Consumes: `health_check`, `canary_check`, `HealthResult`, `CheckRow` from `trading_cli.doctor`; `_AUTH_KEYWORDS` from `tradingagents_cli.llm.invoker`; `create_llm_client` (lazy, inside function).
- Produces (Tasks 3-4 rely on these exact names):
  - `ProviderStatus` dataclass: `name: str`, `installed: bool`, `responding: bool`, `needs_login: bool`, `detail: str`
  - `probe_cli(name: str, timeout_s: float = 30.0) -> ProviderStatus`; `probe_clis(names=("claude", "codex", "gemini"), timeout_s=30.0) -> list[ProviderStatus]`
  - `launch_login(name: str) -> int` (inherited stdio; returns exit code; -1 when executable missing)
  - `LOGIN_ARGS: dict[str, list[str]]`, `INSTALL_HINTS: dict[str, str]`
  - `API_KEY_ENV: dict[str, str | None]` (all 10 providers), `AZURE_EXTRA_ENV = ("AZURE_OPENAI_ENDPOINT", "OPENAI_API_VERSION")`, `SDK_MODULES: dict[str, str]`, `sdk_available(provider: str) -> bool`
  - `validate_api_live(provider: str, model: str, base_url: str | None = None) -> CheckRow` — `HealthResult.OK` on a live reply; `ERROR` with detail starting `"sdk missing"` when the SDK isn't installed; `ERROR` with the exception text otherwise. Never raises.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_setup_probes.py`:

```python
"""Provider readiness probes for the setup wizard (spec §5.2/§6.1)."""

from unittest.mock import MagicMock, patch

from trading_cli.doctor import CheckRow, HealthResult
from trading_cli.setup import probes


def _row(name, status, detail=""):
    return CheckRow(name, status, detail)


class TestProbeCli:
    def test_not_installed(self) -> None:
        with patch("trading_cli.setup.probes.health_check",
                   return_value=_row("gemini", HealthResult.NOT_FOUND, "not on PATH")):
            st = probes.probe_cli("gemini")
        assert st.installed is False
        assert st.responding is False
        assert st.needs_login is False

    def test_responding(self) -> None:
        with patch("trading_cli.setup.probes.health_check",
                   return_value=_row("claude", HealthResult.OK, "/bin/claude")), \
             patch("trading_cli.setup.probes.canary_check",
                   return_value=_row("claude", HealthResult.OK, "responded (2 chars)")):
            st = probes.probe_cli("claude")
        assert st.installed and st.responding and not st.needs_login

    def test_auth_failure_classified_as_needs_login(self) -> None:
        detail = "codex exit 1: Not authenticated. please login to continue"
        with patch("trading_cli.setup.probes.health_check",
                   return_value=_row("codex", HealthResult.OK, "/bin/codex")), \
             patch("trading_cli.setup.probes.canary_check",
                   return_value=_row("codex", HealthResult.ERROR, detail)):
            st = probes.probe_cli("codex")
        assert st.installed and not st.responding and st.needs_login

    def test_other_failure_not_login(self) -> None:
        with patch("trading_cli.setup.probes.health_check",
                   return_value=_row("gemini", HealthResult.OK, "/bin/gemini")), \
             patch("trading_cli.setup.probes.canary_check",
                   return_value=_row("gemini", HealthResult.ERROR,
                                     "gemini exit 1: migrate to the Antigravity suite")):
            st = probes.probe_cli("gemini")
        assert st.installed and not st.responding and not st.needs_login

    def test_probe_clis_covers_all_three(self) -> None:
        with patch("trading_cli.setup.probes.health_check",
                   side_effect=lambda n, timeout_s=5.0: _row(n, HealthResult.NOT_FOUND, "x")):
            statuses = probes.probe_clis()
        assert [s.name for s in statuses] == ["claude", "codex", "gemini"]


class TestLaunchLogin:
    def test_launch_uses_inherited_stdio(self) -> None:
        with patch("trading_cli.setup.probes.shutil.which", return_value="C:/x/claude.cmd"), \
             patch("trading_cli.setup.probes.subprocess.call", return_value=0) as call:
            rc = probes.launch_login("claude")
        assert rc == 0
        args = call.call_args[0][0]
        assert args == ["C:/x/claude.cmd", "/login"]
        assert "stdout" not in call.call_args.kwargs
        assert "creationflags" not in call.call_args.kwargs

    def test_missing_executable_returns_minus_one(self) -> None:
        with patch("trading_cli.setup.probes.shutil.which", return_value=None):
            assert probes.launch_login("codex") == -1

    def test_login_args_table(self) -> None:
        assert probes.LOGIN_ARGS["claude"] == ["/login"]
        assert probes.LOGIN_ARGS["codex"] == ["login"]
        assert probes.LOGIN_ARGS["gemini"] == []


class TestApiTables:
    def test_key_env_names(self) -> None:
        assert probes.API_KEY_ENV["openai"] == "OPENAI_API_KEY"
        assert probes.API_KEY_ENV["anthropic"] == "ANTHROPIC_API_KEY"
        assert probes.API_KEY_ENV["google"] == "GOOGLE_API_KEY"
        assert probes.API_KEY_ENV["qwen"] == "DASHSCOPE_API_KEY"
        assert probes.API_KEY_ENV["glm"] == "ZHIPU_API_KEY"
        assert probes.API_KEY_ENV["ollama"] is None
        assert probes.API_KEY_ENV["azure"] == "AZURE_OPENAI_API_KEY"

    def test_sdk_modules_cover_all_providers(self) -> None:
        for provider in probes.API_KEY_ENV:
            assert probes.SDK_MODULES[provider].startswith("langchain_")


class TestValidateApiLive:
    def test_sdk_missing(self) -> None:
        with patch("trading_cli.setup.probes.importlib.util.find_spec", return_value=None):
            row = probes.validate_api_live("anthropic", "claude-opus-4-6")
        assert row.status == HealthResult.ERROR
        assert row.detail.startswith("sdk missing")
        assert "trading-cli[api]" in row.detail

    def test_live_ok(self) -> None:
        llm = MagicMock()
        llm.invoke.return_value = MagicMock(content="OK")
        client = MagicMock()
        client.get_llm.return_value = llm
        with patch("trading_cli.setup.probes.importlib.util.find_spec", return_value=object()), \
             patch("tradingagents_cli.llm_clients.create_llm_client", return_value=client):
            row = probes.validate_api_live("openai", "gpt-5.4-mini")
        assert row.status == HealthResult.OK

    def test_live_failure_never_raises(self) -> None:
        with patch("trading_cli.setup.probes.importlib.util.find_spec", return_value=object()), \
             patch("tradingagents_cli.llm_clients.create_llm_client",
                   side_effect=RuntimeError("401 unauthorized")):
            row = probes.validate_api_live("openai", "gpt-5.4-mini")
        assert row.status == HealthResult.ERROR
        assert "401" in row.detail
```

Before writing the tests, check what `tradingagents_cli/llm_clients/__init__.py` exports: if `create_llm_client` is NOT re-exported there, patch/import `tradingagents_cli.llm_clients.factory.create_llm_client` instead — the test patch target and the implementation's import must name the same module attribute.

- [ ] **Step 2: Run to verify failure**

Run: `python -m pytest tests/test_setup_probes.py -v`
Expected: FAIL with `ImportError: cannot import name 'probes'`.

- [ ] **Step 3: Implement**

Create `trading_cli/setup/probes.py`:

```python
"""Provider readiness probes for the setup wizard.

CLI providers are probed with the doctor's existing checks: ``health_check``
(installed/launchable) then ``canary_check`` (real one-prompt auth probe).
A canary failure whose detail matches the invoker's auth keywords renders
as "not logged in" — the wizard's ``L`` action launches the real login flow.
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
from dataclasses import dataclass

from trading_cli.doctor import CheckRow, HealthResult, canary_check, health_check
from tradingagents_cli.llm.invoker import _AUTH_KEYWORDS

#: argv AFTER the resolved executable. gemini logs in via its OAuth flow on
#: a bare interactive launch (user exits after authenticating).
LOGIN_ARGS: dict[str, list[str]] = {
    "claude": ["/login"],
    "codex": ["login"],
    "gemini": [],
}

INSTALL_HINTS: dict[str, str] = {
    "claude": "see https://docs.anthropic.com/en/docs/claude-code/setup",
    "codex": "npm install -g @openai/codex",
    "gemini": "npm install -g @google/gemini-cli",
}

#: provider -> API key env var (None: no key needed).
API_KEY_ENV: dict[str, str | None] = {
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "google": "GOOGLE_API_KEY",
    "ollama": None,
    "openrouter": "OPENROUTER_API_KEY",
    "xai": "XAI_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY",
    "qwen": "DASHSCOPE_API_KEY",
    "glm": "ZHIPU_API_KEY",
    "azure": "AZURE_OPENAI_API_KEY",
}

#: Azure needs more than a key (AzureChatOpenAI resolves these itself).
AZURE_EXTRA_ENV = ("AZURE_OPENAI_ENDPOINT", "OPENAI_API_VERSION")

#: provider -> SDK module to probe before a live validation call.
SDK_MODULES: dict[str, str] = {
    "anthropic": "langchain_anthropic",
    "google": "langchain_google_genai",
    **{p: "langchain_openai" for p in (
        "openai", "ollama", "openrouter", "xai", "deepseek", "qwen", "glm", "azure",
    )},
}

_API_INSTALL_HINT = 'pip install "trading-cli[api]"'


@dataclass
class ProviderStatus:
    """One CLI provider's readiness, as shown in the wizard table."""

    name: str
    installed: bool
    responding: bool
    needs_login: bool
    detail: str = ""


def probe_cli(name: str, timeout_s: float = 30.0) -> ProviderStatus:
    """Classify one CLI: not installed / responding / needs login / broken."""
    installed = health_check(name).status != HealthResult.NOT_FOUND
    if not installed:
        return ProviderStatus(name, False, False, False,
                              INSTALL_HINTS.get(name, "not on PATH"))
    row = canary_check(name, timeout_s=timeout_s)
    if row.healthy:
        return ProviderStatus(name, True, True, False, row.detail)
    low = row.detail.lower()
    needs_login = any(k in low for k in _AUTH_KEYWORDS)
    return ProviderStatus(name, True, False, needs_login, row.detail)


def probe_clis(names: tuple[str, ...] = ("claude", "codex", "gemini"),
               timeout_s: float = 30.0) -> list[ProviderStatus]:
    return [probe_cli(name, timeout_s=timeout_s) for name in names]


def launch_login(name: str) -> int:
    """Run the provider's login flow with inherited stdio (fully interactive).

    Deliberately NOT the invoker's piped/hidden-window launch pattern:
    OAuth flows print URLs and prompt the user.
    """
    exe = shutil.which(name)
    if exe is None:
        return -1
    return subprocess.call([exe, *LOGIN_ARGS.get(name, [])])


def sdk_available(provider: str) -> bool:
    return importlib.util.find_spec(SDK_MODULES[provider]) is not None


def validate_api_live(provider: str, model: str,
                      base_url: str | None = None) -> CheckRow:
    """One tiny live call to validate provider+model+key. Never raises."""
    if not sdk_available(provider):
        return CheckRow(provider, HealthResult.ERROR,
                        f"sdk missing — {_API_INSTALL_HINT} (validation skipped; "
                        f"trading-cli doctor re-checks later)")
    try:
        from tradingagents_cli.llm_clients import create_llm_client

        reply = create_llm_client(provider, model, base_url).get_llm().invoke(
            "Reply with the single word OK.")
        return CheckRow(provider, HealthResult.OK,
                        f"responded ({len(str(reply.content))} chars)")
    except Exception as exc:  # SDK exceptions vary per provider — never raise
        return CheckRow(provider, HealthResult.ERROR, str(exc)[:300])
```

(Adjust the `create_llm_client` import path per the Step 1 note if the package `__init__` does not re-export it.)

- [ ] **Step 4: Run the tests**

Run: `python -m pytest tests/test_setup_probes.py -v` → PASS.

- [ ] **Step 5: Commit**

```bash
git add trading_cli/setup/probes.py tests/test_setup_probes.py
git commit -m "feat: setup probes - CLI readiness, login launcher, API key/SDK tables"
```

---

### Task 3: config builders + non-interactive `setup` command

**Files:**
- Create: `trading_cli/setup/wizard.py` (builders + non-interactive path; interactive flow comes in Task 4)
- Modify: `trading_cli/main.py` (register the `setup` command after the `doctor` command's final `ctx.exit(exit_code)` around line 941, before the `config` group at line 944)
- Modify: `trading_cli/setup/__init__.py` (re-export)
- Test: `tests/test_setup_command.py`

**Interfaces:**
- Consumes: Task 1 store functions; Task 2 probes (`validate_api_live`, `API_KEY_ENV`, `AZURE_EXTRA_ENV`); `canary_check`, `HealthResult` from `trading_cli.doctor`; `MODEL_OPTIONS`, `get_model_options` from `tradingagents_cli.llm_clients.model_catalog`.
- Produces (Task 4 + main.py rely on): `AGENT_KEYS` (12 keys), `DEEP_AGENTS = ("research_manager", "portfolio_manager")`, `CLI_PROVIDERS`, `CURATED_API`, `MORE_API`, `build_cli_config(quick_cli: str, deep_cli: str) -> dict`, `build_api_config(provider: str, quick_model: str, deep_model: str, base_url: str | None = None) -> dict`, `default_models(provider: str) -> tuple[str | None, str | None]`, `run_noninteractive(console, *, mode, provider, quick=None, deep=None, api_key_env=None, base_url=None, verify=True) -> int`, and a temporary `run_wizard` stub (replaced in Task 4).

- [ ] **Step 1: Write the failing tests**

Create `tests/test_setup_command.py`:

```python
"""Non-interactive `trading-cli setup` and the config builders (spec §5.1)."""

from unittest.mock import patch

from click.testing import CliRunner

from trading_cli.doctor import CheckRow, HealthResult
from trading_cli.main import cli
from trading_cli.setup import store
from trading_cli.setup.wizard import (
    AGENT_KEYS,
    build_api_config,
    build_cli_config,
    default_models,
)


class TestBuilders:
    def test_cli_simple_maps_all_agents(self) -> None:
        cfg = build_cli_config("claude", "claude")
        assert cfg["llm_provider"] == "cli"
        assert cfg["quick_think_cli"] == "claude"
        assert cfg["deep_think_cli"] == "claude"
        assert set(cfg["agent_cli_mapping"]) == set(AGENT_KEYS)
        assert set(cfg["agent_cli_mapping"].values()) == {"claude"}

    def test_cli_advanced_splits_deep_agents(self) -> None:
        cfg = build_cli_config("codex", "claude")
        mapping = cfg["agent_cli_mapping"]
        assert mapping["research_manager"] == "claude"
        assert mapping["portfolio_manager"] == "claude"
        assert mapping["market_analyst"] == "codex"

    def test_api_config(self) -> None:
        cfg = build_api_config("anthropic", "claude-sonnet-4-6", "claude-opus-4-6")
        assert cfg["llm_provider"] == "anthropic"
        assert cfg["quick_think_llm"] == "claude-sonnet-4-6"
        assert cfg["deep_think_llm"] == "claude-opus-4-6"
        assert "backend_url" not in cfg
        assert "agent_cli_mapping" not in cfg

    def test_api_config_with_base_url(self) -> None:
        cfg = build_api_config("ollama", "qwen3:latest", "qwen3:latest",
                               base_url="http://localhost:11434/v1")
        assert cfg["backend_url"] == "http://localhost:11434/v1"

    def test_default_models_from_catalog_and_without(self) -> None:
        quick, deep = default_models("anthropic")
        assert quick == "claude-sonnet-4-6" and deep == "claude-opus-4-6"
        assert default_models("openrouter") == (None, None)
        assert default_models("azure") == (None, None)


def _ok_row(name):
    return CheckRow(name, HealthResult.OK, "responded (2 chars)")


class TestNonInteractiveCliMode:
    def test_writes_config_after_verify(self) -> None:
        runner = CliRunner()
        with patch("trading_cli.setup.wizard.canary_check",
                   side_effect=lambda n, timeout_s=30.0: _ok_row(n)):
            result = runner.invoke(cli, ["setup", "--mode", "cli",
                                         "--provider", "claude", "--yes"])
        assert result.exit_code == 0, result.output
        saved = store.load_user_config()
        assert saved["llm_provider"] == "cli"
        assert saved["quick_think_cli"] == "claude"

    def test_verify_failure_exits_one_writes_nothing(self) -> None:
        runner = CliRunner()
        with patch("trading_cli.setup.wizard.canary_check",
                   return_value=CheckRow("claude", HealthResult.ERROR,
                                         "claude exit 1: please login")):
            result = runner.invoke(cli, ["setup", "--mode", "cli",
                                         "--provider", "claude", "--yes"])
        assert result.exit_code == 1
        assert store.load_user_config() is None

    def test_no_verify_skips_canary(self) -> None:
        runner = CliRunner()
        with patch("trading_cli.setup.wizard.canary_check") as canary:
            result = runner.invoke(cli, ["setup", "--mode", "cli",
                                         "--provider", "codex", "--yes",
                                         "--no-verify"])
        assert result.exit_code == 0, result.output
        canary.assert_not_called()
        assert store.load_user_config()["quick_think_cli"] == "codex"


class TestNonInteractiveApiMode:
    def test_api_defaults_from_catalog(self, monkeypatch) -> None:
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
        runner = CliRunner()
        with patch("trading_cli.setup.wizard.validate_api_live",
                   return_value=_ok_row("anthropic")):
            result = runner.invoke(cli, ["setup", "--mode", "api",
                                         "--provider", "anthropic", "--yes"])
        assert result.exit_code == 0, result.output
        saved = store.load_user_config()
        assert saved["llm_provider"] == "anthropic"
        assert saved["quick_think_llm"] == "claude-sonnet-4-6"
        assert saved["deep_think_llm"] == "claude-opus-4-6"

    def test_api_without_catalog_requires_models(self) -> None:
        runner = CliRunner()
        result = runner.invoke(cli, ["setup", "--mode", "api",
                                     "--provider", "openrouter", "--yes",
                                     "--no-verify"])
        assert result.exit_code == 2
        assert "--quick-model" in result.output

    def test_api_missing_key_env_fails_with_hint(self, monkeypatch) -> None:
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        runner = CliRunner()
        result = runner.invoke(cli, ["setup", "--mode", "api",
                                     "--provider", "anthropic", "--yes",
                                     "--no-verify"])
        assert result.exit_code == 1
        assert "ANTHROPIC_API_KEY" in result.output

    def test_api_key_env_flag_reads_alternate_var(self, monkeypatch) -> None:
        monkeypatch.setenv("MY_COMPANY_KEY", "sk-corp")
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        runner = CliRunner()
        result = runner.invoke(cli, ["setup", "--mode", "api",
                                     "--provider", "anthropic",
                                     "--api-key-env", "MY_COMPANY_KEY",
                                     "--yes", "--no-verify"])
        assert result.exit_code == 0, result.output
        text = store.env_file_path().read_text(encoding="utf-8")
        assert "ANTHROPIC_API_KEY=sk-corp" in text
```

- [ ] **Step 2: Run to verify failure**

Run: `python -m pytest tests/test_setup_command.py -v`
Expected: FAIL with import errors / "No such command 'setup'".

- [ ] **Step 3: Implement builders + non-interactive path**

Create `trading_cli/setup/wizard.py`:

```python
"""Setup flows: config builders + non-interactive path (interactive: Task 4)."""

from __future__ import annotations

import os

import click
from rich.console import Console

from trading_cli.doctor import HealthResult, canary_check
from trading_cli.setup.probes import (
    API_KEY_ENV,
    AZURE_EXTRA_ENV,
    validate_api_live,
)
from trading_cli.setup.store import (
    env_file_path,
    write_env_entry,
    write_user_config,
)
from tradingagents_cli.llm_clients.model_catalog import MODEL_OPTIONS, get_model_options

#: The 12 upstream agent identifiers (mirrors tradingagents_cli.llm.config.AgentName).
AGENT_KEYS = (
    "fundamentals_analyst", "market_analyst", "news_analyst",
    "social_media_analyst", "bull_researcher", "bear_researcher",
    "research_manager", "trader", "aggressive_debator",
    "conservative_debator", "neutral_debator", "portfolio_manager",
)

#: Agents that use the deep-think choice in advanced mode (matches graph
#: setup: research_manager + portfolio_manager get deep_thinking_llm).
DEEP_AGENTS = ("research_manager", "portfolio_manager")

CLI_PROVIDERS = ("claude", "codex", "gemini")
CURATED_API = ("openai", "anthropic", "google", "ollama", "openrouter")
MORE_API = ("xai", "deepseek", "qwen", "glm", "azure")


def build_cli_config(quick_cli: str, deep_cli: str) -> dict:
    """CLI-mode config: deep agents get deep_cli, the rest quick_cli."""
    return {
        "llm_provider": "cli",
        "quick_think_cli": quick_cli,
        "deep_think_cli": deep_cli,
        "agent_cli_mapping": {
            agent: (deep_cli if agent in DEEP_AGENTS else quick_cli)
            for agent in AGENT_KEYS
        },
    }


def build_api_config(provider: str, quick_model: str, deep_model: str,
                     base_url: str | None = None) -> dict:
    cfg = {
        "llm_provider": provider,
        "quick_think_llm": quick_model,
        "deep_think_llm": deep_model,
    }
    if base_url:
        cfg["backend_url"] = base_url
    return cfg


def default_models(provider: str) -> tuple[str | None, str | None]:
    """Catalog top picks (quick, deep); (None, None) when no catalog exists."""
    if provider not in MODEL_OPTIONS:
        return None, None
    return (get_model_options(provider, "quick")[0][1],
            get_model_options(provider, "deep")[0][1])


def _save(console: Console, cfg: dict) -> None:
    path = write_user_config(cfg)
    console.print(f"Saved setup to [bold]{path}[/bold].")
    console.print("Try: [bold]trading-cli analyze NVDA --date 2026-07-03[/bold]")


def run_wizard(console: Console, verify: bool = True) -> int:
    raise NotImplementedError("interactive wizard lands in the next task")


def run_noninteractive(console: Console, *, mode: str, provider: str,
                       quick: str | None = None, deep: str | None = None,
                       api_key_env: str | None = None,
                       base_url: str | None = None, verify: bool = True) -> int:
    """Flag-driven setup. Returns process exit code (0 ok, 1 failed)."""
    if mode == "cli":
        if provider not in CLI_PROVIDERS:
            raise click.UsageError(
                f"--provider must be one of {', '.join(CLI_PROVIDERS)} in cli mode")
        quick_cli = quick or provider
        deep_cli = deep or provider
        if verify:
            for name in sorted({quick_cli, deep_cli}):
                row = canary_check(name, timeout_s=30.0)
                if row.status != HealthResult.OK:
                    console.print(f"[red]{name} failed verification:[/red] {row.detail}")
                    return 1
        _save(console, build_cli_config(quick_cli, deep_cli))
        return 0

    # API mode ------------------------------------------------------------
    if provider not in API_KEY_ENV:
        raise click.UsageError(
            f"--provider must be one of {', '.join(sorted(API_KEY_ENV))} in api mode")
    cat_quick, cat_deep = default_models(provider)
    quick_model = quick or cat_quick
    deep_model = deep or cat_deep
    if not quick_model or not deep_model:
        raise click.UsageError(
            f"{provider} has no model catalog — pass --quick-model and --deep-model")

    key_var = API_KEY_ENV[provider]
    if key_var is not None:
        source_var = api_key_env or key_var
        value = os.environ.get(source_var)
        if not value:
            console.print(
                f"[red]No API key found:[/red] set {source_var} (or pass "
                f"--api-key-env VAR), then re-run. Key values are never "
                f"accepted as flags.")
            return 1
        write_env_entry(key_var, value)
        console.print(f"Stored {key_var} in [bold]{env_file_path()}[/bold].")

    if verify:
        row = validate_api_live(provider, deep_model, base_url)
        if row.status != HealthResult.OK:
            if row.detail.startswith("sdk missing"):
                console.print(f"[yellow]note:[/yellow] {row.detail}")
            else:
                console.print(f"[red]{provider} failed verification:[/red] {row.detail}")
                return 1

    _save(console, build_api_config(provider, quick_model, deep_model, base_url))
    return 0
```

Update `trading_cli/setup/__init__.py`:

```python
"""Interactive and non-interactive first-run setup for trading-cli."""

from trading_cli.setup.wizard import run_noninteractive, run_wizard

__all__ = ["run_noninteractive", "run_wizard"]
```

- [ ] **Step 4: Register the `setup` command in main.py**

Insert after the doctor command body (after its final `ctx.exit(exit_code)`, before the `@cli.group(name="config")` block):

```python
@cli.command()
@click.option("--mode", type=click.Choice(["cli", "api"]), default=None,
               help="Connection mode: provider CLIs (subscription login) or API keys.")
@click.option("--provider", default=None,
               help="Provider name (cli mode: claude|codex|gemini; api mode: "
                    "openai, anthropic, google, ollama, openrouter, xai, "
                    "deepseek, qwen, glm, azure).")
@click.option("--quick-model", "quick", default=None,
               help="Quick-think model (api mode) or CLI name (cli mode).")
@click.option("--deep-model", "deep", default=None,
               help="Deep-think model (api mode) or CLI name (cli mode).")
@click.option("--api-key-env", "api_key_env", default=None, metavar="VAR",
               help="Read the API key from this env var (values are never flags).")
@click.option("--base-url", "base_url", default=None,
               help="Override the provider base URL (e.g. a local Ollama).")
@click.option("--verify/--no-verify", "verify", default=True, show_default=True,
               help="Validate the chosen provider with one tiny live call.")
@click.option("--yes", "assume_yes", is_flag=True, default=False,
               help="Non-interactive: fail instead of prompting.")
@click.pass_context
def setup(ctx: click.Context, mode: str | None, provider: str | None,
          quick: str | None, deep: str | None, api_key_env: str | None,
          base_url: str | None, verify: bool, assume_yes: bool) -> None:
    """Guided setup: choose your AI provider (CLI login or API key)."""
    console = _make_console()
    if assume_yes or not (sys.stdin.isatty() and sys.stdout.isatty()):
        if not mode or not provider:
            raise click.UsageError(
                "Non-interactive setup needs --mode and --provider "
                "(add --quick-model/--deep-model for providers without a catalog).")
        from trading_cli.setup.wizard import run_noninteractive

        ctx.exit(run_noninteractive(
            console, mode=mode, provider=provider, quick=quick, deep=deep,
            api_key_env=api_key_env, base_url=base_url, verify=verify))
    from trading_cli.setup.wizard import run_wizard

    ctx.exit(run_wizard(console, verify=verify))
```

The tests in this task only exercise the flag path — CliRunner streams are not TTYs, so the `assume_yes or not isatty` branch always takes the non-interactive path under test.

- [ ] **Step 5: Run the tests, then the full suite**

Run: `python -m pytest tests/test_setup_command.py tests/test_setup_probes.py tests/test_setup_store.py -v` → PASS.
Run: `python -m pytest` → green.

- [ ] **Step 6: Commit**

```bash
git add trading_cli/setup tests/test_setup_command.py trading_cli/main.py
git commit -m "feat: trading-cli setup command - config builders and non-interactive path"
```

---

### Task 4: interactive wizard flow

**Files:**
- Modify: `trading_cli/setup/wizard.py` (replace the Task 3 `run_wizard` stub with the real flow)
- Test: `tests/test_setup_wizard.py`

**Interfaces:**
- Consumes: Task 2 probes (`probe_clis`, `launch_login`, `ProviderStatus`), Task 3 builders + `_save`, Task 1 store.
- Produces: `run_wizard(console: Console, verify: bool = True) -> int` (0 saved, 1 cancelled/failed). All user interaction via `click.prompt`/`click.confirm` (so `CliRunner(input=...)` drives it); tables via rich.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_setup_wizard.py`:

```python
"""Interactive wizard flows driven via CliRunner stdin (spec §5.2)."""

from unittest.mock import patch

from click.testing import CliRunner

from trading_cli.doctor import CheckRow, HealthResult
from trading_cli.main import cli
from trading_cli.setup import store
from trading_cli.setup.probes import ProviderStatus


def _statuses(claude="ok", codex="ok", gemini="ok"):
    def one(name, state):
        if state == "ok":
            return ProviderStatus(name, True, True, False, "responded")
        if state == "login":
            return ProviderStatus(name, True, False, True, f"{name} exit 1: please login")
        return ProviderStatus(name, False, False, False, "not on PATH")
    return [one("claude", claude), one("codex", codex), one("gemini", gemini)]


def _ok_row(name):
    return CheckRow(name, HealthResult.OK, "responded (2 chars)")


def _invoke(args, input_text, probes_seq=None, canary_ok=True):
    runner = CliRunner()
    probes_effect = probes_seq or [_statuses(), _statuses(), _statuses()]
    with patch("trading_cli.setup.wizard.probe_clis", side_effect=probes_effect), \
         patch("trading_cli.setup.wizard.canary_check",
               side_effect=lambda n, timeout_s=30.0: _ok_row(n) if canary_ok
               else CheckRow(n, HealthResult.ERROR, "boom")), \
         patch("trading_cli.setup.wizard.launch_login", return_value=0) as login, \
         patch("trading_cli.setup.wizard.validate_api_live",
               return_value=_ok_row("api")):
        # Force the interactive branch: CliRunner streams are not TTYs.
        with patch("trading_cli.main.sys.stdin.isatty", return_value=True, create=True), \
             patch("trading_cli.main.sys.stdout.isatty", return_value=True, create=True):
            result = runner.invoke(cli, args, input=input_text)
    return result, login


class TestCliModeWizard:
    def test_simple_happy_path(self) -> None:
        # mode 1 → pick provider 1 (claude) → no advanced → confirm save
        result, _ = _invoke(["setup"], "1\n1\nn\ny\n")
        assert result.exit_code == 0, result.output
        saved = store.load_user_config()
        assert saved["llm_provider"] == "cli"
        assert set(saved["agent_cli_mapping"].values()) == {"claude"}

    def test_advanced_quick_deep_split(self) -> None:
        # mode 1 → provider 2 (codex) → advanced yes → quick 2 → deep 1 → save
        result, _ = _invoke(["setup"], "1\n2\ny\n2\n1\ny\n")
        assert result.exit_code == 0, result.output
        saved = store.load_user_config()
        assert saved["quick_think_cli"] == "codex"
        assert saved["deep_think_cli"] == "claude"
        assert saved["agent_cli_mapping"]["portfolio_manager"] == "claude"
        assert saved["agent_cli_mapping"]["market_analyst"] == "codex"

    def test_l_login_reprobes_then_select(self) -> None:
        # first probe: codex needs login; after L 2, second probe: all ok
        seq = [_statuses(codex="login"), _statuses()]
        result, login = _invoke(["setup"], "1\nl 2\n2\nn\ny\n", probes_seq=seq)
        assert result.exit_code == 0, result.output
        login.assert_called_once_with("codex")
        assert store.load_user_config()["quick_think_cli"] == "codex"

    def test_quit_writes_nothing(self) -> None:
        result, _ = _invoke(["setup"], "1\nq\n")
        assert result.exit_code == 1
        assert "nothing was changed" in result.output.lower()
        assert store.load_user_config() is None

    def test_declined_summary_writes_nothing(self) -> None:
        result, _ = _invoke(["setup"], "1\n1\nn\nn\n")
        assert result.exit_code == 1
        assert store.load_user_config() is None


class TestApiModeWizard:
    def test_api_happy_path_stores_key_and_models(self) -> None:
        # mode 2 → provider 2 (anthropic) → paste key → no advanced → save
        result, _ = _invoke(["setup"], "2\n2\nsk-test-123\nn\ny\n")
        assert result.exit_code == 0, result.output
        saved = store.load_user_config()
        assert saved["llm_provider"] == "anthropic"
        assert saved["quick_think_llm"] == "claude-sonnet-4-6"
        text = store.env_file_path().read_text(encoding="utf-8")
        assert "ANTHROPIC_API_KEY=sk-test-123" in text
        assert "sk-test-123" not in result.output  # masked input never echoed

    def test_api_key_never_in_config_json(self) -> None:
        _invoke(["setup"], "2\n2\nsk-secret\nn\ny\n")
        raw = store.user_config_path().read_text(encoding="utf-8")
        assert "sk-secret" not in raw
```

Implementation note for the TTY patch: if `patch("trading_cli.main.sys.stdin.isatty", ...)` proves brittle (patching an attribute of a real stream object), switch BOTH the production check and the test to a small helper `_is_interactive() -> bool` in `trading_cli/setup/wizard.py` (`return sys.stdin.isatty() and sys.stdout.isatty()`), import it in main.py, and patch `trading_cli.main._is_interactive`. The helper is the sturdier seam — prefer it if the first test run errors on the patch.

- [ ] **Step 2: Run to verify failure**

Run: `python -m pytest tests/test_setup_wizard.py -v`
Expected: FAIL (NotImplementedError from the Task 3 stub).

- [ ] **Step 3: Implement `run_wizard`**

In `trading_cli/setup/wizard.py`: add imports `from rich.table import Table` and extend the probes import to `from trading_cli.setup.probes import API_KEY_ENV, AZURE_EXTRA_ENV, ProviderStatus, launch_login, probe_clis, validate_api_live`. Replace the stub with:

```python
def _render_cli_table(console: Console, statuses: list[ProviderStatus]) -> None:
    table = Table(title="Provider CLIs")
    table.add_column("#")
    table.add_column("CLI")
    table.add_column("Status")
    for i, st in enumerate(statuses, start=1):
        if not st.installed:
            status = f"[red]not installed[/red] — {st.detail}"
        elif st.responding:
            status = "[green]logged in & responding[/green]"
        elif st.needs_login:
            status = f"[yellow]not logged in — enter L {i} to log in[/yellow]"
        else:
            status = f"[red]not responding[/red] ({st.detail[:80]})"
        table.add_row(str(i), st.name, status)
    console.print(table)


def _pick_cli(console: Console) -> str | None:
    """Status table + selection loop. Returns a CLI name or None (abort)."""
    statuses = probe_clis()
    while True:
        _render_cli_table(console, statuses)
        raw = click.prompt(
            "Pick your provider [1-3], 'L <n>' to log in, R to refresh, Q to quit",
            default="", show_default=False).strip().lower()
        if raw in ("q", "quit"):
            return None
        if raw in ("r", "refresh"):
            statuses = probe_clis()
            continue
        if raw.startswith("l"):
            rest = raw[1:].strip()
            if rest.isdigit() and 1 <= int(rest) <= len(statuses):
                target = statuses[int(rest) - 1]
                if not target.installed:
                    console.print(
                        f"[red]{target.name} is not installed:[/red] {target.detail}")
                    continue
                console.print(f"Launching login for [bold]{target.name}[/bold]…")
                rc = launch_login(target.name)
                if rc != 0:
                    console.print(f"[yellow]login exited with code {rc}[/yellow]")
                statuses = probe_clis()
            continue
        if raw.isdigit() and 1 <= int(raw) <= len(statuses):
            chosen = statuses[int(raw) - 1]
            if chosen.responding:
                return chosen.name
            console.print(
                f"[yellow]{chosen.name} isn't responding yet[/yellow] — "
                f"log in first (L {raw}) or pick another provider.")
            continue
        console.print("Enter 1-3, 'L <n>', R, or Q.")


def _pick_from(console: Console, title: str, options: list[str]) -> str | None:
    """Numbered menu; returns the chosen option, or None on q/quit."""
    while True:
        for i, name in enumerate(options, start=1):
            console.print(f"  {i}. {name}")
        raw = click.prompt(title, default="", show_default=False).strip().lower()
        if raw in ("q", "quit"):
            return None
        if raw.isdigit() and 1 <= int(raw) <= len(options):
            return options[int(raw) - 1]
        console.print(f"Enter 1-{len(options)} or Q.")


def _pick_model(console: Console, provider: str, mode: str, current: str) -> str:
    options = get_model_options(provider, mode) if provider in MODEL_OPTIONS else []
    for i, (label, _value) in enumerate(options, start=1):
        console.print(f"  {i}. {label}")
    raw = click.prompt(f"{mode}-think model", default=current).strip()
    if raw.isdigit() and options and 1 <= int(raw) <= len(options):
        return options[int(raw) - 1][1]
    return raw


def _cancelled(console: Console) -> int:
    console.print("Setup cancelled — nothing was changed.")
    return 1


def run_wizard(console: Console, verify: bool = True) -> int:
    """Interactive setup (spec §5.2). Returns exit code 0/1."""
    try:
        console.print("[bold]Welcome — let's set up your AI provider.[/bold] (~2 minutes)")
        console.print("  1. CLI subscriptions — use the claude/codex/gemini apps "
                      "you're logged into (no API keys)")
        console.print("  2. API keys — direct API access (pay-per-token)")
        mode = click.prompt("How will you connect?", type=click.Choice(["1", "2"]))

        if mode == "1":
            main_cli = _pick_cli(console)
            if main_cli is None:
                return _cancelled(console)
            quick_cli = deep_cli = main_cli
            if click.confirm("Advanced: pick quick-think and deep-think CLIs "
                             "separately?", default=False):
                names = list(CLI_PROVIDERS)
                q = _pick_from(console, "quick-think CLI [1-3]", names)
                d = _pick_from(console, "deep-think CLI [1-3]", names)
                if q is None or d is None:
                    return _cancelled(console)
                quick_cli, deep_cli = q, d
            summary = (f"mode=cli  quick={quick_cli}  deep={deep_cli}  "
                       f"(all 12 agents mapped)")
            if not click.confirm(f"Save this setup?  {summary}", default=True):
                return _cancelled(console)
            if verify:
                for name in sorted({quick_cli, deep_cli}):
                    row = canary_check(name, timeout_s=30.0)
                    if row.status != HealthResult.OK:
                        console.print(f"[red]{name} failed verification:[/red] {row.detail}")
                        return 1
            _save(console, build_cli_config(quick_cli, deep_cli))
            return 0

        # API mode ---------------------------------------------------------
        menu = list(CURATED_API) + ["more…"]
        chosen = _pick_from(console, "Provider [number]", menu)
        if chosen is None:
            return _cancelled(console)
        if chosen == "more…":
            chosen = _pick_from(console, "Provider [number]", list(MORE_API))
            if chosen is None:
                return _cancelled(console)
        provider = chosen

        base_url = None
        if provider == "ollama":
            base_url = click.prompt("Ollama URL",
                                    default="http://localhost:11434/v1")

        key_var = API_KEY_ENV[provider]
        if key_var is not None:
            if os.environ.get(key_var) and click.confirm(
                    f"{key_var} is already set — keep it?", default=True):
                pass
            else:
                value = click.prompt(f"Paste your {key_var}", hide_input=True)
                write_env_entry(key_var, value)
                os.environ.setdefault(key_var, value)
            if provider == "azure":
                for extra in AZURE_EXTRA_ENV:
                    entered = click.prompt(extra, default=os.environ.get(extra, ""))
                    if entered:
                        write_env_entry(extra, entered)
                        os.environ.setdefault(extra, entered)

        quick_model, deep_model = default_models(provider)
        if quick_model is None:
            quick_model = click.prompt(f"{provider} quick-think model name")
            deep_model = click.prompt(f"{provider} deep-think model name",
                                      default=quick_model)
        if click.confirm("Advanced: choose quick/deep models from the catalog?",
                         default=False):
            quick_model = _pick_model(console, provider, "quick", quick_model)
            deep_model = _pick_model(console, provider, "deep", deep_model)

        summary = f"mode=api  provider={provider}  quick={quick_model}  deep={deep_model}"
        if not click.confirm(f"Save this setup?  {summary}", default=True):
            return _cancelled(console)
        if verify:
            row = validate_api_live(provider, deep_model, base_url)
            if row.status != HealthResult.OK:
                if row.detail.startswith("sdk missing"):
                    console.print(f"[yellow]note:[/yellow] {row.detail}")
                else:
                    console.print(f"[red]{provider} failed verification:[/red] {row.detail}")
                    return 1
        _save(console, build_api_config(provider, quick_model, deep_model, base_url))
        return 0
    except (KeyboardInterrupt, click.Abort, EOFError):
        return _cancelled(console)
```

MANDATORY adjustment while transcribing the API branch above (plan deviation 6): do NOT call `write_env_entry` at entry time. Collect entries in a local `pending_env: dict[str, str]` (key prompt and the Azure extras append to it; also `os.environ.setdefault` immediately so the live validation call can see the key), then write them right before `_save`:

```python
        for var, value in pending_env.items():
            write_env_entry(var, value)
        _save(console, build_api_config(provider, quick_model, deep_model, base_url))
```

This keeps "nothing written until the final confirm" strictly true for both the config AND the env file.

- [ ] **Step 4: Run the tests, then the full suite**

Run: `python -m pytest tests/test_setup_wizard.py tests/test_setup_command.py -v` → PASS.
Run: `python -m pytest` → green. If a wizard test hangs, a prompt consumed the wrong input line — compare the `input=` script against the prompt order.

- [ ] **Step 5: Commit**

```bash
git add trading_cli/setup tests/test_setup_wizard.py
git commit -m "feat: interactive setup wizard - provider table, L-to-login, API key entry"
```

---

### Task 5: user-config layer, env-file load, first-run offer

**Files:**
- Modify: `trading_cli/main.py` — `cli()` group body (~lines 171-174), `_load_config` (~153-168), `analyze` (new `--no-user-config` option + first-run offer inserted immediately before the `_load_config` try-block at ~line 245)
- Test: `tests/test_user_config_layer.py`

**Interfaces:**
- Consumes: `load_env_file`, `load_user_config`, `user_config_path` (Task 1); `run_wizard` (Task 4).
- Produces: `_load_config(config_path: Path | None, use_user_config: bool = True) -> dict[str, Any]` (existing callers unchanged via the default); `analyze --no-user-config` flag; credentials.env applied for every command.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_user_config_layer.py`:

```python
"""User-config precedence, env-file startup load, first-run offer (spec §6.2/§6.7)."""

import json
import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from trading_cli.doctor import CheckRow, HealthResult
from trading_cli.main import _load_config, cli
from trading_cli.setup import store


@pytest.fixture
def workdir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _write_user_config(cfg: dict) -> None:
    store.user_config_path().parent.mkdir(parents=True, exist_ok=True)
    store.user_config_path().write_text(json.dumps(cfg), encoding="utf-8")


FULL_MAPPING = {
    "fundamentals_analyst": "claude", "market_analyst": "claude",
    "news_analyst": "claude", "social_media_analyst": "claude",
    "bull_researcher": "claude", "bear_researcher": "claude",
    "research_manager": "claude", "trader": "claude",
    "aggressive_debator": "claude", "conservative_debator": "claude",
    "neutral_debator": "claude", "portfolio_manager": "claude",
}


class TestPrecedence:
    def test_user_config_overlays_defaults(self) -> None:
        _write_user_config({"quick_think_cli": "claude",
                            "agent_cli_mapping": FULL_MAPPING})
        cfg = _load_config(None)
        assert cfg["quick_think_cli"] == "claude"
        assert cfg["deep_think_cli"] == "claude"  # untouched default

    def test_explicit_config_beats_user_config(self, tmp_path: Path) -> None:
        _write_user_config({"quick_think_cli": "claude",
                            "agent_cli_mapping": FULL_MAPPING})
        explicit = tmp_path / "explicit.json"
        explicit.write_text(json.dumps({"quick_think_cli": "codex"}),
                            encoding="utf-8")
        cfg = _load_config(explicit)
        assert cfg["quick_think_cli"] == "codex"
        assert cfg["agent_cli_mapping"] == FULL_MAPPING  # user layer still under

    def test_no_user_config_skips_layer(self) -> None:
        _write_user_config({"quick_think_cli": "claude",
                            "agent_cli_mapping": FULL_MAPPING})
        cfg = _load_config(None, use_user_config=False)
        assert cfg["quick_think_cli"] == "codex"  # built-in default


class TestEnvFileStartup:
    def test_cli_group_loads_env_file(self, monkeypatch) -> None:
        store.write_env_entry("SETUPTEST_STARTUP", "loaded")
        monkeypatch.delenv("SETUPTEST_STARTUP", raising=False)
        runner = CliRunner()
        result = runner.invoke(cli, ["doctor"])
        assert os.environ.get("SETUPTEST_STARTUP") == "loaded"
        os.environ.pop("SETUPTEST_STARTUP", None)


def _tty(monkeypatch, value: bool) -> None:
    monkeypatch.setattr("trading_cli.main._is_interactive", lambda: value)


class TestFirstRunOffer:
    def _run_analyze(self, extra=(), input_text=None):
        runner = CliRunner()

        def graph_ok(config, ticker, trade_date, progress, ctx):
            return ({"final_trade_decision": f"HOLD — fine for {ticker}."}, None)

        with patch("trading_cli.main._run_graph", graph_ok), \
             patch("trading_cli.main.run_canary",
                   side_effect=lambda names, timeout_s=60.0: [
                       CheckRow(n, HealthResult.OK, "stub")
                       for n in sorted(set(names))]):
            return runner.invoke(
                cli, ["analyze", "MU", "--date", "2026-07-03", *extra],
                input=input_text)

    def test_offer_shown_on_tty_without_config(self, workdir, monkeypatch) -> None:
        _tty(monkeypatch, True)
        wizard = MagicMock(return_value=0)
        with patch("trading_cli.main.run_wizard", wizard, create=True), \
             patch("trading_cli.setup.wizard.run_wizard", wizard):
            result = self._run_analyze(input_text="y\n")
        assert "run setup now" in result.output.lower()
        wizard.assert_called_once()

    def test_offer_declined_proceeds_with_defaults(self, workdir, monkeypatch) -> None:
        _tty(monkeypatch, True)
        result = self._run_analyze(input_text="n\n")
        assert result.exit_code == 0, result.output

    def test_no_offer_when_not_tty(self, workdir, monkeypatch) -> None:
        _tty(monkeypatch, False)
        result = self._run_analyze()
        assert "run setup now" not in result.output.lower()
        assert result.exit_code == 0, result.output

    def test_no_offer_when_config_exists(self, workdir, monkeypatch) -> None:
        _tty(monkeypatch, True)
        _write_user_config({"agent_cli_mapping": FULL_MAPPING})
        result = self._run_analyze()
        assert "run setup now" not in result.output.lower()

    def test_no_offer_with_no_user_config_flag(self, workdir, monkeypatch) -> None:
        _tty(monkeypatch, True)
        result = self._run_analyze(extra=["--no-user-config"])
        assert "run setup now" not in result.output.lower()
```

(The `_is_interactive` helper is the patch seam — see Step 3. If Task 4 already added it, reuse; the offer test patches `trading_cli.main.run_wizard` where main.py imports it — match the import style used in Step 3c: since main.py imports it inside the function from `trading_cli.setup.wizard`, patch `trading_cli.setup.wizard.run_wizard`; drop the redundant first patch if so.)

- [ ] **Step 2: Run to verify failure**

Run: `python -m pytest tests/test_user_config_layer.py -v`
Expected: FAIL (`_load_config` lacks the parameter; no offer text; env var not loaded).

- [ ] **Step 3: Implement**

(a) Add near the other small helpers in main.py (and use it in the `setup` command's TTY check from Task 3 too):

```python
def _is_interactive() -> bool:
    """Both streams are TTYs — safe to prompt (never true under CliRunner/CI)."""
    return sys.stdin.isatty() and sys.stdout.isatty()
```

(b) `cli()` group body:

```python
@click.group()
@click.version_option(__version__, "-V", "--version")
def cli() -> None:
    """Multi-Agent Trading Research CLI — research only, not financial advice."""
    # Fill os.environ gaps from the wizard-written credentials file. Real
    # environment variables always win (load_env_file is setdefault-only).
    from trading_cli.setup.store import load_env_file

    load_env_file()
```

(c) `_load_config`:

```python
def _load_config(config_path: Path | None, use_user_config: bool = True) -> dict[str, Any]:
    cfg = dict(DEFAULT_CONFIG)
    if use_user_config:
        from trading_cli.setup.store import load_user_config

        user_cfg = load_user_config()
        if user_cfg:
            cfg.update(user_cfg)
    if config_path is not None:
        with open(config_path, encoding="utf-8") as f:
            user = json.load(f)
        cfg.update(user)
```

(rest of the function — the AppConfig validation — unchanged).

(d) `analyze`: add after the `--strict-providers` option:

```python
@click.option("--no-user-config", "no_user_config", is_flag=True, default=False,
               help="Ignore the saved user config ($TRADINGAGENTS_HOME/config.json); "
                    "use built-in defaults plus --config only.")
```

add `no_user_config: bool` to the signature; insert immediately BEFORE the `_load_config` try-block:

```python
    # First-run offer (spec §6.7): interactive terminal, nothing saved yet.
    from trading_cli.setup.store import user_config_path

    if (config_path is None and not no_user_config
            and not user_config_path().exists() and _is_interactive()):
        if click.confirm("No saved setup found — run setup now?", default=True):
            from trading_cli.setup.wizard import run_wizard

            if run_wizard(console) != 0:
                ctx.exit(1)
```

and change the config load to `config = _load_config(config_path, use_user_config=not no_user_config)`.

- [ ] **Step 4: Run the tests, then the full suite**

Run: `python -m pytest tests/test_user_config_layer.py -v` → PASS.
Run: `python -m pytest` → green. The Task 1 autouse home isolation guarantees no existing test picks up a user config; `_is_interactive()` is False under CliRunner, so no existing analyze test sees the offer.

- [ ] **Step 5: Commit**

```bash
git add trading_cli/main.py tests/test_user_config_layer.py
git commit -m "feat: persistent user config layer, credentials autoload, first-run setup offer"
```

---

### Task 6: desk startup hook, `api` extra, README quickstart, final verification

**Files:**
- Modify: `trading_desk/__main__.py` (env-file load after arg parsing, before app construction — args parsed ~line 37, app constructed ~line 40), `pyproject.toml` (api extra after the pdf extra), `README.md` (Quickstart), spec §8 (plan-deviations row)

- [ ] **Step 1: Desk env-file load**

In `trading_desk/__main__.py`, between `args = parser.parse_args(...)` and `TradingDeskApp(...)`:

```python
    # Wizard-stored credentials reach API-mode child runs via inherited env.
    from trading_cli.setup.store import load_env_file

    load_env_file()
```

- [ ] **Step 2: pyproject `api` extra**

After the `pdf` extra:

```toml
# API-mode SDKs (the setup wizard detects absence and prints this extra).
api = [
    "langchain-openai>=0.2",
    "langchain-anthropic>=0.2",
    "langchain-google-genai>=2.0",
]
```

- [ ] **Step 3: README Quickstart**

Rewrite the top setup section to lead with:

```markdown
## Quickstart

    pip install -e .
    trading-cli setup      # pick your AI provider: CLI login or API key
    trading-cli analyze NVDA --date 2026-07-03

`trading-cli setup` shows which provider CLIs are installed and logged in
(enter `L <n>` to launch a login right there), or stores an API key in
`~/.tradingagents/credentials.env` and picks sensible models. Running
`analyze` in an interactive terminal with no saved setup offers the wizard
automatically. API mode needs the SDK extra: `pip install -e .[api]`.
Power users: `--no-user-config` ignores the saved setup; `TRADINGAGENTS_HOME`
relocates it; `trading-cli setup --mode api --provider anthropic --yes`
scripts it.
```

Keep the existing CLI install/login table as reference below it; keep every deeper section unchanged.

- [ ] **Step 4: Spec addendum**

Append to `docs/superpowers/specs/2026-07-03-setup-wizard-design.md` §8:

```markdown
| Plan refinements | wizard canary timeout 30s; openrouter/azure free-text models; --no-verify flag; re-run merges over existing config; buffered env writes at save time | 60s canary; catalog-only; always-verify; refuse when config exists; write-on-entry |
```

- [ ] **Step 5: Full verification + real smoke**

Run: `python -m pytest` → all green, coverage ≥ 90.
Real non-interactive smoke (claude CLI is installed and logged in on this machine):

```bash
cd "D:/project/Multi-Agent Trading Research CLI"
TRADINGAGENTS_HOME=./outputs/_setup_smoke python -m trading_cli.main setup --mode cli --provider claude --yes
cat ./outputs/_setup_smoke/config.json
```

Expected: exit 0, "Saved setup to …", config.json with `"llm_provider": "cli"` and a 12-agent all-claude mapping (this exercises a REAL canary against the live claude CLI). Delete `outputs/_setup_smoke/` afterwards (git-ignored anyway).

- [ ] **Step 6: Commit**

```bash
git add trading_desk/__main__.py pyproject.toml README.md docs/superpowers/specs/2026-07-03-setup-wizard-design.md
git commit -m "feat: desk credentials autoload, api extra, setup-first quickstart docs"
```
