"""This module tests :mod:`pybls.exceptions`."""

from __future__ import annotations  # For postponed evaluation of annotations

from wrapkit import http  # For wrapkit's quota error

from pybls import BLSError, QuotaExhausted, exceptions  # For the exception classes


def test_exception_hierarchy() -> None:
    """This function checks that BLSError is a RuntimeError; QuotaExhausted is wrapkit's."""
    assert issubclass(BLSError, RuntimeError)
    assert exceptions.BLSError is BLSError
    assert QuotaExhausted is http.QuotaExhausted is exceptions.QuotaExhausted
