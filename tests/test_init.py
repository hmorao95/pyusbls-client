"""This module tests :mod:`pybls` itself: the exports and the versions."""

from __future__ import annotations  # For postponed evaluation of annotations

from pathlib import Path  # For the repository files
from typing import TYPE_CHECKING  # For the type-checking-only import block

from wrapkit.http import QuotaExhausted  # For wrapkit's quota error

import pybls  # For the version and the public names
from pybls import BLS  # For the exported client

if TYPE_CHECKING:
    pass


# Package surface
# --------------------------------------------------------------------------- #
def test_exports() -> None:
    """This function checks that the package re-exports the public names."""
    assert pybls.BLS is BLS
    assert pybls.QuotaExhausted is QuotaExhausted


def test_version_matches_citation() -> None:
    """This function checks that the version in pyproject.toml, CITATION.cff and the README agree."""
    root = Path(__file__).parents[1]
    pyproject = (root / "pyproject.toml").read_text("utf-8")
    citation = (root / "CITATION.cff").read_text("utf-8")
    readme = (root / "README.md").read_text("utf-8")
    version = pyproject.split('version = "', 1)[1].split('"', 1)[0]
    assert f'version: "{version}"' in citation
    assert f"(v{version})" in readme


def test_package_version() -> None:
    """This function checks that ``pybls.__version__`` is the version in pyproject.toml."""
    root = Path(__file__).resolve().parents[1]
    pyproject = (root / "pyproject.toml").read_text("utf-8")
    assert pybls.__version__ == pyproject.split('version = "', 1)[1].split('"', 1)[0]


def test_public_names() -> None:
    """This function checks that every exported name is importable from the package."""
    assert sorted(pybls.__all__) == [
        "BASE_URL",
        "BLS",
        "BLSError",
        "DATA_URL",
        "MAX_SERIES",
        "MAX_SERIES_KEYED",
        "MAX_YEARS",
        "MAX_YEARS_KEYED",
        "QuotaExhausted",
        "RATE_LIMIT",
        "RATE_LIMIT_KEYED",
        "main",
    ]
    for name in pybls.__all__:
        assert hasattr(pybls, name)
