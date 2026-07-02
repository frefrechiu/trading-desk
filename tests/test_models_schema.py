"""Schema 1.1 round-trip and 1.0 backward compatibility (spec §5.3)."""

from trading_cli.exporters.models import (
    SCHEMA_VERSION,
    AgentResult,
    RunResult,
)


class TestSchema11:
    def test_schema_version_bumped(self) -> None:
        assert SCHEMA_VERSION == "1.1"

    def test_agent_result_roundtrip_with_stance(self) -> None:
        row = AgentResult(name="Market analyst", cli="codex",
                          stance="Bullish", tldr="Uptrend intact.")
        parsed = AgentResult.model_validate_json(row.model_dump_json())
        assert parsed.stance == "Bullish"
        assert parsed.tldr == "Uptrend intact."

    def test_legacy_10_result_json_still_loads(self) -> None:
        legacy = {
            "schema_version": "1.0",
            "run_id": "20260702T000000-cafe",
            "ticker": "MU",
            "as_of": "2026-07-02",
            "status": "complete",
        }
        parsed = RunResult.model_validate(legacy)
        assert parsed.tearsheet == []
        assert parsed.agents == []

    def test_legacy_agent_rows_default_none(self) -> None:
        parsed = AgentResult.model_validate(
            {"name": "Fundamentals analysis", "cli": "claude", "status": "ok"}
        )
        assert parsed.stance is None
        assert parsed.tldr is None
