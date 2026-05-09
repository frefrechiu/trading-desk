import pytest
import warnings
from tradingagents_cli.llm_clients.factory import create_llm_client

def test_create_llm_client_valid_model():
    # This should not emit a warning for a known model
    # We use 'anthropic' and 'claude-sonnet-4-6' which is in catalog
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        # We don't actually need to instantiate the client if it fails on API key, 
        # but create_llm_client calls the constructor.
        # Most constructors just store the model name.
        try:
            create_llm_client("anthropic", "claude-sonnet-4-6")
        except Exception:
            # We don't care if it fails due to missing API keys, 
            # we just want to check the warning which happens BEFORE the return.
            pass
        
        # Check that no UserWarning was issued for recognized model
        assert not any(issubclass(warn.category, UserWarning) and "not recognized" in str(warn.message) for warn in w)

def test_create_llm_client_invalid_model_emits_warning():
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        try:
            create_llm_client("anthropic", "non-existent-model")
        except Exception:
            pass
        
        assert any(issubclass(warn.category, UserWarning) and "not recognized" in str(warn.message) for warn in w)

def test_create_llm_client_unknown_provider_raises_error():
    with pytest.raises(ValueError, match="Unsupported LLM provider"):
        create_llm_client("unknown-provider", "some-model")
