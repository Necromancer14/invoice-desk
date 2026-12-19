"""The suite never sends a trace: conftest forces tracing off and removes the LangSmith key, whatever the machine has set."""
import os

from invoice_desk import tracing


def test_tracing_is_off_during_tests():
    assert os.environ["LANGSMITH_TRACING"] == "false"
    assert os.environ["LANGCHAIN_TRACING_V2"] == "false"
    assert "LANGSMITH_API_KEY" not in os.environ
    assert "LANGCHAIN_API_KEY" not in os.environ
    assert tracing.enabled() is False
