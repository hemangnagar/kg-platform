import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def state(tmp_path, monkeypatch):
    """Each test gets its own store and reports folder."""
    monkeypatch.setenv("KG_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("KG_DATA_DIR", raising=False)
    monkeypatch.delenv("KG_NEO4J_URI", raising=False)
    return tmp_path / "state"


@pytest.fixture
def enron_fixture(state, monkeypatch):
    monkeypatch.setenv("KG_DATA_DIR", str(ROOT / "packs" / "enron" / "fixtures"))
    return state


@pytest.fixture
def no_network(monkeypatch):
    """Fail loudly if anything tries to build a paid provider."""
    import kg.providers as p

    def boom(*a, **k):
        raise AssertionError("a paid provider was created")

    monkeypatch.setattr(p.AnthropicProvider, "__init__", boom)
