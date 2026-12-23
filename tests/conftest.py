"""Fixtures of every test."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def unsigned(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test repositories' commits are not signed, whatever the user's git configuration says:
    with a global commit.gpgsign, each one waits on the user's key."""
    for i, key in enumerate(("commit.gpgsign", "tag.gpgsign")):
        monkeypatch.setenv(f"GIT_CONFIG_KEY_{i}", key)
        monkeypatch.setenv(f"GIT_CONFIG_VALUE_{i}", "false")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "2")
