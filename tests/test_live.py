"""
This module holds one live smoke test against the BLS API.

It is marked ``live`` and runs only with ``pytest -m live``.
"""

from __future__ import annotations  # For postponed evaluation of annotations

from typing import TYPE_CHECKING  # For the type-checking-only import block

import pandas as pd  # For the expected timestamps
import pytest  # For the live marker

from pybls import BLS  # For the live client

if TYPE_CHECKING:
    pass


# Live
# --------------------------------------------------------------------------- #
@pytest.mark.live
def test_live_smoke() -> None:
    """This function checks that the real API answers one small query (one query of the daily quota)."""
    frame = BLS().get_data("CUUR0000SA0,LNS14000000", 2024, 2025)
    assert set(frame["series_id"]) == {"CUUR0000SA0", "LNS14000000"}
    assert set(frame["frequency"]) <= {"monthly", "annual_average"}
    # October 2025 was not published (lapse in appropriations): missing.
    assert frame["value"].dropna().gt(0).all()
    assert frame["date"].min() == pd.Timestamp("2024-01-01")
