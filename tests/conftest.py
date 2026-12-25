import pytest

@pytest.fixture(autouse=True)
def no_real_model(monkeypatch):
    """Tests never call OpenRouter, even when .env holds a key."""
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
