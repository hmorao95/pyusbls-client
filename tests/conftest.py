"""Shared pytest fixtures."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
import wrapkit.http

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(autouse=True)
def sleeps(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path_factory: pytest.TempPathFactory,
    request: pytest.FixtureRequest,
) -> list[float]:
    """
    Record sleeps instead of sleeping, and isolate the throttle and quota.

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
    monkeypatch.setattr("pybls.client.time.sleep", recorded.append)
    monkeypatch.setattr(
        wrapkit.http, "_ledger_path", lambda key, _dir: ledgers / f"{key}.json"
    )
    monkeypatch.delenv("BLS_API_KEY", raising=False)
    return recorded
