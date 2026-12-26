"""
This module is the public package interface for :mod:`pybls`.

This package wraps the U.S. Bureau of Labor Statistics (BLS) Public Data API:
the observations of any number of series (split into counted queries under
the API's series, year and daily caps), the latest observation of each
series, catalog metadata, the survey list, and incremental CSV updates. The
implementation lives in :mod:`pybls.client` (the client),
:mod:`pybls.exceptions`, :mod:`pybls.arguments` (series ids and years),
:mod:`pybls.parsing` (BLS answers), :mod:`pybls.incremental` and
:mod:`pybls.cli` (the command line); the names most callers need are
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

from __future__ import annotations  # For postponed evaluation of annotations

from pybls.cli import main  # For re-exporting the CLI entry point
from pybls.client import (
    BASE_URL,  # For re-exporting the API base URL
    BLS,  # For re-exporting the client
    DATA_URL,  # For re-exporting the data URL
    MAX_SERIES,  # For re-exporting the series cap without a key
    MAX_SERIES_KEYED,  # For re-exporting the series cap with a key
    MAX_YEARS,  # For re-exporting the year cap without a key
    MAX_YEARS_KEYED,  # For re-exporting the year cap with a key
    RATE_LIMIT,  # For re-exporting the limit without a key
    RATE_LIMIT_KEYED,  # For re-exporting the limit with a key
)
from pybls.exceptions import BLSError, QuotaExhausted  # For re-exporting the exceptions

#: The package version (also in pyproject.toml and CITATION.cff).
__version__ = "0.2.0"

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
