"""
This module defines the exceptions raised by :mod:`pybls`.

:class:`BLSError` is an error answer from the BLS API.
:class:`~wrapkit.http.QuotaExhausted` (from wrapkit, re-exported here) means
the daily query quota is used up and nothing was sent.
"""

from __future__ import annotations  # For postponed evaluation of annotations

# Raised by wrapkit's throttle before a query past the daily quota.
from wrapkit.http import QuotaExhausted  # For re-exporting wrapkit's quota error


class BLSError(RuntimeError):
    """This class is an error answer from the BLS API."""


__all__ = ["BLSError", "QuotaExhausted"]
