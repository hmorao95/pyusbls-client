"""Tests for :mod:`pybls.exceptions`."""

from __future__ import annotations

from wrapkit import http

from pybls import BLSError, QuotaExhausted, exceptions


def test_exception_hierarchy() -> None:
    """BLSError is a RuntimeError; QuotaExhausted is wrapkit's."""
    assert issubclass(BLSError, RuntimeError)
    assert exceptions.BLSError is BLSError
    assert QuotaExhausted is http.QuotaExhausted is exceptions.QuotaExhausted
