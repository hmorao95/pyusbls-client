"""Tests for :mod:`pybls.arguments`: years and series ids."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pandas as pd
import pytest

from pybls import arguments

if TYPE_CHECKING:
    pass


def test_this_year() -> None:
    """The current year is a plausible int."""
    assert arguments._this_year() >= 2026


@pytest.mark.parametrize(
    ("value", "year"),
    [
        (2020, 2020),
        ("2020", 2020),
        ("2020-06", 2020),
        (pd.Timestamp("2019-05-01"), 2019),
    ],
)
def test_year(value: object, year: int) -> None:
    """Years are read from ints, text and dates."""
    assert arguments._year(value) == year
