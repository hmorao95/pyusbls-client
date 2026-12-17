"""Incremental CSV updates: the last stored date and matching text dtypes (no HTTP)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pandas as pd  # The tabular data type returned throughout.

if TYPE_CHECKING:
    # polars is an optional extra, imported lazily at runtime (as_polars).
    from pathlib import Path


def _text_like(prior: pd.DataFrame, fresh: pd.DataFrame) -> pd.DataFrame:
    """
    Give the stored text columns the fresh frame's ``string`` dtype.

    A CSV is read back as plain objects, and a column that is all missing
    there (no footnote yet, the tidy ``unit``) would make pandas 2 warn when
    the stored and fresh rows are concatenated.

    Args:
        prior (pd.DataFrame): The stored rows.
        fresh (pd.DataFrame): The fresh rows.

    Returns:
        pd.DataFrame: A copy of ``prior`` with matching text dtypes.
    """
    out = prior.copy()
    for col in fresh.columns:
        if col in out.columns and pd.api.types.is_string_dtype(fresh[col].dtype):
            out[col] = out[col].astype("string")
    return out


def _last_date(path: Path) -> pd.Timestamp | None:
    """
    Return the last stored date of the series that lags most in a CSV.

    Annual averages are left out: they are dated 1 January of their year.

    Args:
        path (Path): The CSV.

    Returns:
        pd.Timestamp | None: The earliest of the series' last dates, or
        ``None`` for a missing or empty file.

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
    return dates.groupby(stored["series_id"]).max().min()
