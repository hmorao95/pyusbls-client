"""This module tests :mod:`pybls.incremental`."""

from __future__ import annotations  # For postponed evaluation of annotations

from typing import TYPE_CHECKING  # For imports needed only by the type checker

import pandas as pd  # For building the test frames

from pybls import incremental  # For the incremental helpers

if TYPE_CHECKING:
    from pathlib import Path  # For the temporary path type


def test_last_date_is_the_most_lagging_series(tmp_path: Path) -> None:
    """This function checks that the last date is the earliest of the series' last dates; a missing file has none."""
    path = tmp_path / "bls.csv"
    path.write_text(
        "series_id,date\nA,2024-01-01\nA,2024-03-01\nB,2024-02-01\n", "utf-8"
    )
    assert incremental._last_date(path) == pd.Timestamp("2024-02-01")
    assert incremental._last_date(tmp_path / "missing.csv") is None


def test_text_like_matches_string_dtypes() -> None:
    """This function checks that stored text columns take the fresh frame's string dtype."""
    prior = pd.DataFrame({"footnotes": [None], "value": [1.0]})
    fresh = pd.DataFrame(
        {"footnotes": pd.Series(["x"], dtype="string"), "value": [2.0]}
    )
    out = incremental._text_like(prior, fresh)
    assert out["footnotes"].dtype == "string"
    assert out["value"].dtype == "float64"
    assert prior["footnotes"].dtype == object
