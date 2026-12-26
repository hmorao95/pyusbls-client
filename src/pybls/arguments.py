"""
This module checks and splits the arguments of a query: series ids and years (no HTTP).

Each query is capped in series and years; the helpers here split a request
into chunks of those caps.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import datetime as dt  # For the current year and start/end dates
import re  # For splitting series ids and reading years
from collections.abc import Iterable  # For telling one series id from several
from typing import TYPE_CHECKING  # For imports needed only by the type checker

if TYPE_CHECKING:
    # Imported only for type checking; these names are used purely in annotations.
    from collections.abc import Mapping, Sequence  # For the argument types


# A series id: upper-case letters, digits, "_", "-" and "#".
_SERIES_ID = re.compile(r"^[A-Z0-9_#-]+$")


# --------------------------------------------------------------------------- #
# Argument parsing
# --------------------------------------------------------------------------- #
def _series_ids(values: object) -> list[str]:
    """
    This function parses series ids: one id, a ``,``/``;``/space-separated string, or a list.

    Ids are upper-cased (BLS ids hold no lower-case letters) and duplicates
    are dropped, keeping the first.

    Args:
        values (object): The argument.

    Returns:
        list[str]: The distinct ids in order.

    Raises:
        ValueError: If no id is given, or an id holds a character BLS does
            not allow.
    """
    if isinstance(values, str):
        items: Iterable[object] = re.split(r"[,;\s]+", values)
    elif isinstance(values, Iterable):
        items = values
    else:
        items = [values]
    ids = list(dict.fromkeys(str(v).strip().upper() for v in items if str(v).strip()))
    if not ids:
        msg = "No series id given."
        raise ValueError(msg)
    bad = [s for s in ids if not _SERIES_ID.match(s)]
    if bad:
        msg = f"Not a BLS series id (letters, digits, '_', '-' and '#' only): {bad!r}."
        raise ValueError(msg)
    return ids


def _year(value: object) -> int:
    """
    This function reads a year from an int, a date or text such as ``2020`` or ``2020-06``.

    Args:
        value (object): The argument.

    Returns:
        int: The year.

    Raises:
        ValueError: If no four-digit year can be read.
    """
    if isinstance(value, dt.date):
        return value.year
    text = str(value).strip()
    found = re.match(r"^(\d{4})(?:\b|[-/]|$)", text)
    if not found:
        msg = f"Not a year: {value!r} (give a four-digit year such as 2020)."
        raise ValueError(msg)
    return int(found[1])


def _this_year() -> int:
    """
    This function returns the current year in UTC.

    Returns:
        int: The year.
    """
    return dt.datetime.now(dt.UTC).year


def _span(start: object, end: object) -> tuple[int, int]:
    """
    This function resolves the first and last year of a query.

    Args:
        start (object): The first year; ``None`` for two years before ``end``
            (three years, the API's own default).
        end (object): The last year; ``None`` for the current year.

    Returns:
        tuple[int, int]: The first and last year.

    Raises:
        ValueError: If ``start`` comes after ``end``.
    """
    last = _this_year() if end is None else _year(end)
    first = last - 2 if start is None else _year(start)
    if first > last:
        msg = f"start ({first}) is after end ({last})."
        raise ValueError(msg)
    return first, last


def _chunks(items: Sequence[str], size: int) -> list[list[str]]:
    """
    This function splits a list into consecutive pieces of at most ``size`` items.

    Args:
        items (Sequence[str]): The items.
        size (int): The largest piece.

    Returns:
        list[list[str]]: The pieces, in order.
    """
    return [list(items[i : i + size]) for i in range(0, len(items), size)]


def _year_spans(first: int, last: int, size: int) -> list[tuple[int, int]]:
    """
    This function splits a span of years into consecutive spans of at most ``size`` years.

    Args:
        first (int): The first year.
        last (int): The last year.
        size (int): The longest span.

    Returns:
        list[tuple[int, int]]: ``(first, last)`` of each span, in order.
    """
    return [(y, min(y + size - 1, last)) for y in range(first, last + 1, size)]


def _queries(
    windows: Mapping[tuple[int, int], Sequence[str]], max_series: int, max_years: int
) -> list[tuple[list[str], tuple[int, int]]]:
    """
    This function splits a request into queries under the caps.

    Args:
        windows (Mapping[tuple[int, int], Sequence[str]]): The series to fetch,
            by the first and last year asked for.
        max_series (int): Series per query.
        max_years (int): Years per query.

    Returns:
        list[tuple[list[str], tuple[int, int]]]: The series and the first and
        last year of each query.
    """
    return [
        (chunk, span)
        for (first, last), ids in windows.items()
        for chunk in _chunks(ids, max_series)
        for span in _year_spans(first, last, max_years)
    ]
