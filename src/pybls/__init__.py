"""
Public package interface for :mod:`pybls`.

This package wraps the U.S. Bureau of Labor Statistics (BLS) Public Data API:
the observations of any number of series (split into counted queries under
the API's series, year and daily caps), the latest observation of each
series, catalog metadata, the survey list, and incremental CSV updates. The
implementation lives in :mod:`pybls.core`; the names most callers need are
re-exported here, so ``from pybls import BLS`` is enough.

Exports:
    BLS: The client.
    BLSError: An error answer from the BLS API.
    QuotaExhausted: The daily query quota is used up (from wrapkit).
    BASE_URL: Root of the BLS Public Data API v2.
    DATA_URL: The time-series data endpoint.
    RATE_LIMIT: The limit enforced without a key (25 queries a day).
    RATE_LIMIT_KEYED: The limit enforced with a key (500 queries a day).
    MAX_SERIES: Series per query without a key (25).
    MAX_SERIES_KEYED: Series per query with a key (50).
    MAX_YEARS: Years per query without a key (10).
    MAX_YEARS_KEYED: Years per query with a key (20).
    main: Entry point for the ``python-fire`` command-line interface.
"""

from __future__ import annotations

from pybls.core import (
    BASE_URL,
    BLS,
    DATA_URL,
    MAX_SERIES,
    MAX_SERIES_KEYED,
    MAX_YEARS,
    MAX_YEARS_KEYED,
    RATE_LIMIT,
    RATE_LIMIT_KEYED,
    BLSError,
    QuotaExhausted,
    main,
)

__all__ = [
    "BASE_URL",
    "BLS",
    "DATA_URL",
    "MAX_SERIES",
    "MAX_SERIES_KEYED",
    "MAX_YEARS",
    "MAX_YEARS_KEYED",
    "RATE_LIMIT",
    "RATE_LIMIT_KEYED",
    "BLSError",
    "QuotaExhausted",
    "main",
]
