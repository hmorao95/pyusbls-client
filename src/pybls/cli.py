"""
This module provides the command-line interface: the ``pyusbls-client`` console script and ``python -m pybls``.

A small :class:`_Cli` facade over :class:`~pybls.client.BLS` that
`python-fire <https://github.com/google/python-fire>`_ turns into subcommands.
:func:`cli` is the console-script entry point: it sets UTF-8 on redirected
output and runs :func:`main`.

Command line:
    pyusbls-client data CUUR0000SA0,LNS14000000 --start 2015 --out cpi.csv
    pyusbls-client latest LNS14000000
"""

from __future__ import annotations  # For postponed evaluation of annotations

import io  # For rewrapping redirected output as UTF-8
import sys  # For the standard streams
from pathlib import Path  # For the update_csv output path
from typing import TYPE_CHECKING, Any  # For type hints

import requests  # For catching request errors to report them cleanly

# Shared plumbing of the wrappers (logging, throttle, retries, CLI, frames).
from wrapkit.cli import (
    as_text,  # For the parser that keeps arguments as text
    resolve_out,  # For routing bare output filenames into outputs/
    run,  # For running Fire with clean error reporting
    set_parse_fns,  # For attaching the parsers to the commands
)
from wrapkit.io import write_frame  # For writing a result to a file
from wrapkit.log import configure_logging  # For the CLI's console and log-file handlers

from pybls.client import BLS, _log  # For the default client and its logger
from pybls.incremental import _last_date  # For telling whether a CSV has rows

if TYPE_CHECKING:
    # polars is an optional extra, imported lazily at runtime (as_polars).
    import pandas as pd  # For the DataFrame type


# Marks the handlers the CLI installs, so a second call replaces them.
_CLI_HANDLER_FLAG = "_pybls_cli_handler"


# --------------------------------------------------------------------------- #
# Command line
# --------------------------------------------------------------------------- #
# CLI arguments kept as typed: python-fire would read ``2015`` as a number
# (fine) but ``A,B`` as a tuple and ``01`` as 1.
_RAW_TEXT_ARGS = ("series", "start", "end", "survey")

# Bare boolean flags pinned to True by main(), so ``--tidy`` works anywhere.
_BOOL_FLAGS = ("tidy", "calculations", "annual_average", "catalog")


class _Cli:
    """
    This class is the command-line facade over :class:`BLS`, exposed through python-fire.

    Each method becomes a subcommand. Tables are returned as text; with
    ``--out`` the result is written instead (the suffix picks CSV, Excel,
    Parquet or JSON) and a bare filename goes into ``outputs/``. Several
    series ids are separated by ``,``. The key is read from ``BLS_API_KEY``,
    never from a flag (flags end up in shell histories).
    """

    def __init__(self, log_level: str = "WARNING", log_file: str | None = None) -> None:
        """
        This method sets up CLI logging and a default :class:`BLS` client.

        Tests replace ``BLS`` with a client fed by a fake API.

        Args:
            log_level (str): Console log threshold: ``DEBUG``, ``INFO``,
                ``WARNING`` (default) or ``ERROR``; logs go to stderr.
            log_file (str | None): Append a full DEBUG log to this file; a
                bare filename is written into ``outputs/``.
        """
        configure_logging(
            _log,
            log_level,
            resolve_out(log_file) if log_file else None,
            flag=_CLI_HANDLER_FLAG,
        )
        self._bls = BLS()

    @staticmethod
    def _show(frame: pd.DataFrame, out: str | None) -> str:
        """
        This method renders a frame as text, or writes it to ``out``.

        Args:
            frame (pd.DataFrame): The result.
            out (str | None): Destination; the suffix picks the format.

        Returns:
            str: The table, or a status line naming the file written.
        """
        if out:
            written = write_frame(frame, resolve_out(out))
            return f"Wrote {len(frame):,} rows -> {written}"
        # Every digit: pandas rounds a column of large and small numbers.
        return frame.to_string(index=False, float_format=str)

    def data(
        self,
        series: str,
        start: str | None = None,
        end: str | None = None,
        calculations: bool = False,  # ruff: ignore[boolean-annotated-positional-parameter, boolean-positional-parameter-default] - a Fire flag
        annual_average: bool = False,  # ruff: ignore[boolean-annotated-positional-parameter, boolean-positional-parameter-default] - a Fire flag
        tidy: bool = False,  # ruff: ignore[boolean-annotated-positional-parameter, boolean-positional-parameter-default] - a Fire flag
        out: str | None = None,
    ) -> str:
        """
        This method fetches the observations of one or more series.

        Args:
            series (str): Series ids, separated by ``,``.
            start (str | None): First year; the last three years by default.
            end (str | None): Last year; the current year by default.
            calculations (bool): Add net and percent changes (needs a key).
            annual_average (bool): Add annual figures: averages, or totals
                for flows such as hires (needs a key).
            tidy (bool): Return the tidy long shape.
            out (str | None): Write to this file instead.

        Returns:
            str: The table or a status line.
        """
        frame = self._bls.get_data(
            series,
            as_text(start),
            as_text(end),
            calculations=calculations,
            annual_average=annual_average,
            tidy=tidy,
        )
        return self._show(frame, out)

    def latest(
        self,
        series: str,
        tidy: bool = False,  # ruff: ignore[boolean-annotated-positional-parameter, boolean-positional-parameter-default] - a Fire flag
        out: str | None = None,
    ) -> str:
        """
        This method shows the latest observation of each series.

        Args:
            series (str): Series ids, separated by ``,``.
            tidy (bool): Return the tidy long shape.
            out (str | None): Write to this file instead.

        Returns:
            str: The table or a status line.
        """
        return self._show(self._bls.latest(series, tidy=tidy), out)

    def catalog(self, series: str, out: str | None = None) -> str:
        """
        This method shows the catalog metadata of series (needs a key).

        Args:
            series (str): Series ids, separated by ``,``.
            out (str | None): Write to this file instead.

        Returns:
            str: The table or a status line.
        """
        return self._show(self._bls.catalog(series), out)

    def surveys(self, survey: str | None = None, out: str | None = None) -> str:
        """
        This method lists the BLS surveys, or describes one.

        Args:
            survey (str | None): A survey abbreviation; all when omitted.
            out (str | None): Write to this file instead.

        Returns:
            str: The table or a status line.
        """
        return self._show(self._bls.surveys(survey), out)

    def update_csv(
        self,
        path: str,
        series: str,
        start: str | None = None,
        lookback_years: int = 5,
        calculations: bool = False,  # ruff: ignore[boolean-annotated-positional-parameter, boolean-positional-parameter-default] - a Fire flag
        tidy: bool = False,  # ruff: ignore[boolean-annotated-positional-parameter, boolean-positional-parameter-default] - a Fire flag
    ) -> str:
        """
        This method incrementally updates a CSV and reports the row count.

        Args:
            path (str): CSV to create or update; a bare name goes to ``outputs/``.
            series (str): Series ids, separated by ``,``. One the CSV does
                not hold yet is fetched from its first year.
            start (str | None): First year on the initial run (while the CSV
                is missing, empty or holds no rows); ignored later.
            lookback_years (int): Years re-fetched on later runs, not before
                the CSV's first year; 200 re-fetches the whole CSV.
            calculations (bool): Add net and percent changes (needs a key).
            tidy (bool): Keep the CSV in the tidy long shape.

        Returns:
            str: A status line with the number of rows added or revised.
        """
        path = resolve_out(path)
        kwargs: dict[str, Any] = {"tidy": tidy, "calculations": calculations}
        if start and _last_date(Path(path)) is None:
            kwargs["start"] = as_text(start)
        changed = self._bls.update_csv(
            path, series, lookback_years=lookback_years, **kwargs
        )
        return f"Wrote {len(changed):,} new/revised rows -> {path}"


# Fire stores parse functions on the methods themselves; registering them here
# means fire.Fire(_Cli, ...) behaves the same in tests as through main().
set_parse_fns(_Cli, dict.fromkeys(_RAW_TEXT_ARGS, str))


def main() -> None:
    """
    This function runs the Fire-generated command-line interface.

    An expected error (bad series id or year, missing key for a keyed
    feature, quota used up, BLS error, HTTP failure) prints a concise
    ``Error: ...`` message on stderr and exits with code 1; the traceback
    goes to the log.
    """
    run(
        _Cli,
        name="pyusbls-client",
        logger=_log,
        expected=(ValueError, RuntimeError, requests.RequestException),
        bool_flags=_BOOL_FLAGS,
    )


def _utf8_pipes() -> None:
    """
    This function writes UTF-8 to stdout and stderr when they are pipes or files.

    On Windows, Python writes to a pipe or a file in the ANSI code page
    (cp1252), so text outside it piped to another program or redirected to a
    file arrives garbled. An interactive console is left alone: Python already
    writes Unicode to it. The original streams are changed, as colorama
    (imported with colorlog) wraps ``sys.stdout`` on Windows and writes
    through to them.
    """
    for stream in (sys.__stdout__, sys.__stderr__):
        if isinstance(stream, io.TextIOWrapper) and not stream.isatty():
            stream.reconfigure(encoding="utf-8")


def cli() -> None:
    """
    This function runs the ``pyusbls-client`` console script (and ``python -m pybls``).

    The console-script wrapper passes the entry point's return value to
    ``sys.exit``; this returns ``None``, so a successful command exits 0
    after Fire has printed its output. Piped output is UTF-8.
    """
    _utf8_pipes()
    main()
