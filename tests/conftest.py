"""This module provides shared pytest fixtures."""

from __future__ import annotations  # For postponed evaluation of annotations

from typing import TYPE_CHECKING  # For imports needed only by the type checker

import pytest  # For fixtures and monkeypatching
import wrapkit.http  # For resetting the shared throttle state

if TYPE_CHECKING:
    from pathlib import Path  # For the temporary ledger path type


@pytest.fixture(autouse=True)
def sleeps(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path_factory: pytest.TempPathFactory,
    request: pytest.FixtureRequest,
) -> list[float]:
    """
    This function records sleeps instead of sleeping, and isolates the throttle and quota.

    The client's throttle is shared by key across the process and its daily
    quota is counted in a ledger under the home directory. Without this every
    test would wait, inherit the previous test's request history, and count
    against the real ledger. ``BLS_API_KEY`` is removed so tests run keyless
    unless they pass a key. The live test is left alone: it really waits,
    counts against the real ledger and uses the real key, if any.

    Args:
        monkeypatch (pytest.MonkeyPatch): Patches the sleeps, the shared
            throttle state, the ledger location and the environment.
        tmp_path_factory (pytest.TempPathFactory): Gives the ledger directory.
        request (pytest.FixtureRequest): Tells the live test apart.

    Returns:
        list[float]: Every sleep requested during the test, in order.
    """
    recorded: list[float] = []
    if request.node.get_closest_marker("live"):
        return recorded
    ledgers: Path = tmp_path_factory.mktemp("ledgers")
    monkeypatch.setattr(wrapkit.http, "_SHARED", {})
    monkeypatch.setattr("wrapkit.http.time.sleep", recorded.append)
    monkeypatch.setattr(
        wrapkit.http, "_ledger_path", lambda key, _dir: ledgers / f"{key}.json"
    )
    monkeypatch.delenv("BLS_API_KEY", raising=False)
    return recorded
