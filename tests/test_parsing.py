"""Tests for :mod:`pybls.parsing`: period codes and footnotes."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pandas as pd
import pytest

from pybls import incremental, parsing

if TYPE_CHECKING:
    pass


# Helpers
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("period", "date", "frequency"),
    [
        ("M01", "2020-01-01", "monthly"),
        ("M12", "2020-12-01", "monthly"),
        ("M13", "2020-01-01", "annual_average"),
        ("Q04", "2020-10-01", "quarterly"),
        ("Q05", "2020-01-01", "annual_average"),
        ("S02", "2020-07-01", "semiannual"),
        ("S03", "2020-01-01", "annual_average"),
        ("A01", "2020-01-01", "annual"),
        ("M00", None, None),
        ("A02", None, None),
        ("W01", None, None),
    ],
)
def test_period_date(period: str, date: str | None, frequency: str | None) -> None:
    """Period codes map to the period's first day and frequency."""
    stamp, freq = parsing._period_date(2020, period)
    assert stamp == (None if date is None else pd.Timestamp(date))
    assert freq == frequency


def test_footnotes_odd_shapes(tmp_path: Path) -> None:
    """Footnotes that are not objects are skipped; a missing CSV has no date."""
    assert parsing._footnotes([{}, "x", {"text": "only text"}]) == "only text"
    assert parsing._footnotes(None) is None
    assert incremental._last_date(tmp_path / "missing.csv") is None
