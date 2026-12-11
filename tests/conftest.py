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
def enron_mail(state, tmp_path, monkeypatch):
    """Three throwaway emails in a temporary maildir, so the cost gate can be tested without the download."""
    box = tmp_path / "data" / "data" / "maildir" / "sender-a" / "sent_items"
    box.mkdir(parents=True)
    for i in range(1, 4):
        (box / f"{i}.").write_text(
            f"Message-ID: <{i}.test@example.com>\nDate: Mon, {i} Oct 2001 09:00:00 -0700\n"
            f"From: sender.a@example.com\nTo: reader.b@example.com\nSubject: test {i}\n\n"
            f"Test message number {i}.\n")
    monkeypatch.setenv("KG_DATA_DIR", str(tmp_path / "data"))
    return state


@pytest.fixture
def no_network(monkeypatch):
    """Fail loudly if anything tries to build a paid provider."""
    import kg.providers as p

    def boom(*a, **k):
        raise AssertionError("a paid provider was created")

    monkeypatch.setattr(p.AnthropicProvider, "__init__", boom)
