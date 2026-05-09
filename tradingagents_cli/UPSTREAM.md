# Vendored Upstream — TradingAgents

This directory tree is vendored from
[TauricResearch/TradingAgents](https://github.com/TauricResearch/TradingAgents)
under Apache-2.0.

- **Pinned commit**: `7e9e7b83c7fcc18d941300b253c6ed24d985788d`
- **Pinned date**: 2026-05-01 19:23:23 +0000
- **License**: Apache-2.0 (see LICENSE in upstream)

## Files we modified

| File | Change |
|---|---|
| `__init__.py` | (ours, never overwritten) re-exports the cli_llm package |
| `default_config.py` | appended CLI dispatch keys (`llm_provider="cli"`, `deep_think_cli`, `quick_think_cli`, `agent_cli_mapping`, etc.) |
| `graph/trading_graph.py` | added `elif provider == "cli":` branch in `__init__`, building `build_llm_registry(config)` instead of calling `create_llm_client` |
| `graph/setup.py` | accept optional `llm_registry` + `agent_cli_mapping`; `_llm_for_agent` dispatch helper |
| `llm/` (new package) | our CLI wrappers — does not exist upstream |

## Files added but NOT modified
The rest of `agents/`, `dataflows/`, `llm_clients/`, and `graph/*.py` (other than the
two files above) are bit-exact copies of upstream and should remain so.

## Diffing against upstream HEAD

```powershell
git clone https://github.com/TauricResearch/TradingAgents.git /tmp/TA-fresh
diff -r /tmp/TA-fresh/tradingagents_cli tradingagents_cli
```
