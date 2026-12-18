"""This module tests :mod:`pybls.arguments`: years and series ids."""

from __future__ import annotations  # For postponed evaluation of annotations

from typing import TYPE_CHECKING  # For the type-checking-only import block

import pandas as pd  # For the expected timestamps
import pytest  # For parametrising

from pybls import arguments  # For the argument helpers

if TYPE_CHECKING:
    pass


def test_this_year() -> None:
    """This function checks that the current year is a plausible int."""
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
    """This function checks that years are read from ints, text and dates."""
    assert arguments._year(value) == year
