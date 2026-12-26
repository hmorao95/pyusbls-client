"""This module handles incremental CSV updates: the series and dates a CSV holds (no HTTP)."""

from __future__ import annotations  # For postponed evaluation of annotations

from typing import TYPE_CHECKING, NamedTuple  # For type hints and the record type

import pandas as pd  # For reading the stored CSV and its dtypes

if TYPE_CHECKING:
    # polars is an optional extra, imported lazily at runtime (as_polars).
    from pathlib import Path  # For the CSV path type


class _Held(NamedTuple):
    """This class says what a CSV holds: its series, those with annual figures, and its dates."""

    series: set[str]
    #: The series with a row of frequency ``annual_average``.
    annual: set[str]
    #: The first date stored, of any series.
    first: pd.Timestamp
    #: The last date stored of the series that lags most.
    last: pd.Timestamp


def _last_date(path: Path) -> pd.Timestamp | None:
    """
    This function returns the last stored date of the series that lags most in a CSV.

    Args:
        path (Path): The CSV.

    Returns:
        pd.Timestamp | None: The earliest of the series' last dates, or
        ``None`` for a missing or empty file.
    """
    held = _held(path)
    return None if held is None else held.last


def _held(path: Path) -> _Held | None:
    """
    This function returns the series and dates a CSV holds.

    Args:
        path (Path): The CSV.

    Returns:
        _Held | None: What it holds, or ``None`` for a missing or empty file.

    Raises:
        ValueError: If the file has no ``series_id`` and ``date`` columns.
    """
    if not path.exists() or not path.stat().st_size:
        return None
    header = pd.read_csv(path, nrows=0).columns
    if not {"series_id", "date"} <= set(header):
        msg = f"{path} has no 'series_id' and 'date' columns; is it a BLS extract?"
        raise ValueError(msg)
    stored = pd.read_csv(path, dtype=str, keep_default_na=False, na_values=[""])
    stored = stored.dropna(subset=["series_id", "date"])
    if stored.empty:
        return None
    dates = pd.to_datetime(stored["date"], format="ISO8601")
    ids = stored["series_id"]
    annual = (
        ids[stored["frequency"] == "annual_average"]
        if "frequency" in stored.columns
        else ()
    )
    return _Held(
        series=set(ids),
        annual=set(annual),
        first=dates.min(),
        last=dates.groupby(ids).max().min(),
    )
