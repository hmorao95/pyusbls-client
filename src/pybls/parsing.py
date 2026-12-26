"""This module reads BLS answers: period codes, footnotes, observations and the frames (no HTTP)."""

from __future__ import annotations  # For postponed evaluation of annotations

import re  # For reading period codes
from typing import TYPE_CHECKING, Any  # For type hints

import pandas as pd  # For building the DataFrames

# Shared plumbing of the wrappers (logging, throttle, retries, CLI, frames).
from wrapkit.frames import as_polars as _to_polars  # For the polars conversion
from wrapkit.frames import tidy_frame  # For the shared tidy shape

if TYPE_CHECKING:
    # Imported only for type checking; these names are used purely in annotations.
    from collections.abc import Mapping  # For the series mapping type

    # polars is an optional extra, imported lazily at runtime (as_polars).
    import polars as pl  # For the polars return type


# A BLS period code: a letter and two digits.
_PERIOD = re.compile(r"^([MQSA])(\d{2})$")

# Period codes of annual figures: M13 for monthly series, Q05 for quarterly
# ones, S03 for semiannual ones. BLS calls them "Annual": averages for most
# series, totals for flows such as hires.
_ANNUAL_AVERAGE = frozenset({"M13", "Q05", "S03"})

# Frequency of each period letter, and the highest regular period number.
_FREQUENCY = {"M": "monthly", "Q": "quarterly", "S": "semiannual", "A": "annual"}
_LAST_PERIOD = {"M": 12, "Q": 4, "S": 2, "A": 1}
_MONTHS_PER_PERIOD = {"M": 1, "Q": 3, "S": 6, "A": 12}

# Columns of a data frame, before any calculation columns.
_DATA_COLUMNS = [
    "date",
    "series_id",
    "frequency",
    "year",
    "period",
    "period_name",
    "value",
    "footnotes",
]

# The dimensions of the tidy shape.
_TIDY_DIMS = ["series_id", "frequency"]

# The calculation blocks of a keyed answer, and their column prefixes.
_CALCULATIONS = {"net_changes": "net_change", "pct_changes": "pct_change"}


# --------------------------------------------------------------------------- #
# Answer parsing
# --------------------------------------------------------------------------- #
def _period_date(year: int, period: str) -> tuple[pd.Timestamp | None, str | None]:
    """
    This function turns a BLS year and period code into the period's first day and frequency.

    ``M01``-``M12`` are months, ``Q01``-``Q04`` quarters, ``S01``-``S02``
    halves and ``A01`` the year. ``M13``, ``Q05`` and ``S03`` are annual
    figures: they are dated 1 January and have the frequency
    ``annual_average``, so they never share a key with the January, first
    quarter or first half value. For flows such as hires the figure is the
    total of the year, not its average.

    Args:
        year (int): The year.
        period (str): The period code.

    Returns:
        tuple[pd.Timestamp | None, str | None]: The first day and the
        frequency (``monthly``, ``quarterly``, ``semiannual``, ``annual`` or
        ``annual_average``), or ``(None, None)`` for an unknown code.
    """
    code = str(period).strip().upper()
    if code in _ANNUAL_AVERAGE:
        return pd.Timestamp(year=year, month=1, day=1), "annual_average"
    found = _PERIOD.match(code)
    if not found:
        return None, None
    letter, number = found[1], int(found[2])
    if not 1 <= number <= _LAST_PERIOD[letter]:
        return None, None
    month = _MONTHS_PER_PERIOD[letter] * (number - 1) + 1
    return pd.Timestamp(year=year, month=month, day=1), _FREQUENCY[letter]


def _footnotes(notes: object) -> str | None:
    """
    This function joins an observation's footnotes as ``code: text`` pairs.

    Args:
        notes (object): The ``footnotes`` list of an observation (BLS sends
            ``[{}]`` when there is none).

    Returns:
        str | None: The notes joined by ``"; "``, or ``None`` when empty.
    """
    parts = []
    for note in notes if isinstance(notes, list) else []:
        if not isinstance(note, dict):
            continue
        code = str(note.get("code") or "").strip()
        text = str(note.get("text") or "").strip()
        if code or text:
            parts.append(f"{code}: {text}" if code and text else code or text)
    return "; ".join(parts) or None


def _observation_rows(series: Mapping[str, Any]) -> list[dict[str, Any]]:
    """
    This function turns one series of an answer into rows.

    Args:
        series (Mapping[str, Any]): An item of ``Results.series``.

    Returns:
        list[dict[str, Any]]: One dict per observation, with the calculation
        columns (``net_change_1``, ``pct_change_12``, ...) when the answer has
        them and a private ``_latest`` flag.
    """
    sid = str(series.get("seriesID", ""))
    rows = []
    for obs in series.get("data") or []:
        year = int(obs["year"])
        date, frequency = _period_date(year, obs["period"])
        row: dict[str, Any] = {
            "date": date,
            "series_id": sid,
            "frequency": frequency,
            "year": year,
            "period": obs["period"],
            "period_name": obs.get("periodName"),
            "value": obs.get("value"),
            "footnotes": _footnotes(obs.get("footnotes")),
            "_latest": str(obs.get("latest", "")).lower() == "true",
        }
        for block, prefix in _CALCULATIONS.items():
            for months, change in (
                (obs.get("calculations") or {}).get(block, {}).items()
            ):
                row[f"{prefix}_{months}"] = change
        rows.append(row)
    return rows


def _calculation_order(column: str) -> tuple[int, int]:
    """
    This function returns the sort key of a calculation column: net before percent, then by months.

    Args:
        column (str): Such as ``pct_change_12``.

    Returns:
        tuple[int, int]: The sort key.
    """
    prefix, _, months = column.rpartition("_")
    rank = list(_CALCULATIONS.values()).index(prefix)
    return rank, int(months) if months.isdigit() else 0


def _data_frame(rows: list[dict[str, Any]]) -> pd.DataFrame:
    """
    This function builds the typed, sorted data frame from observation rows.

    Values are numbers (BLS writes ``-`` for a value it does not publish,
    which becomes NaN), years are ``Int64``, and text columns are ``string``.

    Args:
        rows (list[dict[str, Any]]): Rows from :func:`_observation_rows`.

    Returns:
        pd.DataFrame: The columns in :data:`_DATA_COLUMNS`, any calculation
        columns, and the private ``_latest`` flag; sorted by series, year and
        period.
    """
    calcs = sorted(
        {c for row in rows for c in row if c.startswith(tuple(_CALCULATIONS.values()))},
        key=_calculation_order,
    )
    frame = pd.DataFrame(rows, columns=[*_DATA_COLUMNS, *calcs, "_latest"])
    frame["date"] = pd.to_datetime(frame["date"]).astype("datetime64[ns]")
    frame["year"] = frame["year"].astype("Int64")
    for col in ("series_id", "frequency", "period", "period_name", "footnotes"):
        frame[col] = frame[col].astype("string")
    for col in ["value", *calcs]:
        frame[col] = pd.to_numeric(frame[col], errors="coerce").astype("float64")
    frame["_latest"] = frame["_latest"].astype(bool)
    frame = frame.drop_duplicates(subset=["series_id", "year", "period"], keep="last")
    return frame.sort_values(["series_id", "year", "period"], ignore_index=True)


def _to_tidy(frame: pd.DataFrame) -> pd.DataFrame:
    """
    This function puts a data frame into the tidy shape shared with the sibling wrappers.

    Args:
        frame (pd.DataFrame): From :func:`_data_frame`.

    Returns:
        pd.DataFrame: ``date``, ``series_id``, ``frequency``, ``value``,
        ``unit`` (always missing: the data API reports no unit) and
        ``footnotes``.
    """
    # tidy_frame sorts stably by the dimensions then date; sorting the source
    # the same way first keeps its rows in step, so the footnotes line up.
    ordered = frame.sort_values([*_TIDY_DIMS, "date"], kind="stable")
    ordered = ordered.reset_index(drop=True)
    tidy = tidy_frame(ordered, _TIDY_DIMS)
    tidy["footnotes"] = pd.Series(
        ordered["footnotes"].to_numpy(), index=tidy.index, dtype="string"
    )
    return tidy


def _finish(
    frame: pd.DataFrame, *, tidy: bool, as_polars: bool
) -> pd.DataFrame | pl.DataFrame:
    """
    This function drops the private columns and applies the output options.

    Args:
        frame (pd.DataFrame): From :func:`_data_frame`.
        tidy (bool): Return the tidy shape.
        as_polars (bool): Return a polars DataFrame.

    Returns:
        pd.DataFrame | pl.DataFrame: The result.
    """
    out = _to_tidy(frame) if tidy else frame.drop(columns="_latest")
    return _to_polars(out, "pyusbls-client") if as_polars else out
