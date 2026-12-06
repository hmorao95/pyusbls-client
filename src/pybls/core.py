"""
Client and helpers for the U.S. Bureau of Labor Statistics (BLS) Public Data API.

BLS serves its time series (CPI, employment, unemployment, wages, prices,
productivity and more) through the Public Data API rooted at
``https://api.bls.gov/publicAPI/v2/``. Data come from one endpoint,
``timeseries/data/``, which takes a JSON POST with a list of series ids, a
start year and an end year, plus optional flags for catalog metadata, net and
percent changes and annual averages (those three need a registration key).

The API caps every query: without a key (version 1 limits) 25 series and
10 years per query and 25 queries a day; with a free key (``BLS_API_KEY``)
50 series, 20 years and 500 queries a day. Both allow 50 requests per 10
seconds. :class:`BLS` hides that behind a small, typed client:

  * :meth:`BLS.get_data` fetches any number of series over any span of years,
    splitting the request into chunks of the per-query series and year caps
    (each chunk is one counted query) and returning one frame with a ``date``
    parsed from the BLS period code (``M01``-``M12``, ``M13`` annual average,
    ``Q01``-``Q05``, ``S01``-``S03``, ``A01``) and the footnotes kept;
  * :meth:`BLS.latest` returns the latest observation of each series;
  * :meth:`BLS.catalog` returns the series' catalog metadata (keyed only);
  * :meth:`BLS.surveys` lists the BLS surveys;
  * :meth:`BLS.update_csv` and :meth:`BLS.new_observations` keep a long CSV
    current with new and revised rows.

Every request waits on one throttle held to the API's limit, and the daily
quota is counted over a rolling 24 hours (on disk, by wrapkit), so the client
raises :class:`~wrapkit.http.QuotaExhausted` before sending a query too many.
Keyless and keyed queries are separate quotas and are counted apart. Nothing
else is stored on disk: every call goes to the API.

The module also defines a small :class:`_Cli` facade that `python-fire
<https://github.com/google/python-fire>`_ turns into a command-line interface.

Data source (key optional, free):
    https://www.bls.gov/developers/

Example:
    >>> from pybls import BLS
    >>> bls = BLS()  # reads BLS_API_KEY from the environment, if set
    >>> bls.get_data(["CUUR0000SA0", "LNS14000000"], start=2015)
    >>> bls.latest("CUUR0000SA0")

Command line:
    pybls-client data CUUR0000SA0,LNS14000000 --start 2015 --out cpi.csv
    pybls-client latest LNS14000000
"""

from __future__ import annotations

import datetime as dt  # The current year, and dates passed as start/end.
import os  # Reads the BLS_API_KEY environment variable.
import re  # Splits series ids and reads period codes.
import time  # Sleeps between retries of a POST.
from collections.abc import Iterable  # Tells one series id from several.
from pathlib import Path  # Paths of the files written.
from typing import TYPE_CHECKING, Any, Literal, overload

import pandas as pd  # The tabular data type returned throughout.
import requests  # HTTP client for the BLS API.

# Shared plumbing of the wrappers (logging, throttle, retries, CLI, frames).
from wrapkit.cli import as_text, resolve_out, run, set_parse_fns
from wrapkit.frames import as_polars as _to_polars
from wrapkit.frames import tidy_frame
from wrapkit.http import (
    RETRY_ERRORS,
    QuotaExhausted,
    RateLimit,
    RetryPolicy,
    Throttle,
    get_with_retries,
    user_agent,
)
from wrapkit.incremental import read_existing, select_new, upsert
from wrapkit.io import write_frame
from wrapkit.log import RedactFilter, configure_logging, package_logger

if TYPE_CHECKING:
    # Imported only for type checking; these names are used purely in annotations.
    from collections.abc import Mapping, Sequence

    # polars is an optional extra, imported lazily at runtime (as_polars).
    import polars as pl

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

# Package name, also the logger name.
_PACKAGE = "pybls"

#: Root of the BLS Public Data API, version 2.
BASE_URL = "https://api.bls.gov/publicAPI/v2/"

#: The time-series data endpoint (POST a JSON query).
DATA_URL = f"{BASE_URL}timeseries/data/"

# Where the limits below are stated.
_LIMITS_SOURCE = "https://www.bls.gov/developers/api_faqs.htm (read 2026-12-05)"

#: The request limit without a key (version 1 limits): 25 queries a day and
#: 50 requests per 10 seconds, enforced as one request every 0.2 s.
RATE_LIMIT = RateLimit(requests_per_second=5.0, per_day=25, source=_LIMITS_SOURCE)

#: The request limit with a registration key: 500 queries a day and 50
#: requests per 10 seconds, enforced as one request every 0.2 s.
RATE_LIMIT_KEYED = RateLimit(
    requests_per_second=5.0, per_day=500, source=_LIMITS_SOURCE
)

#: Series per query without a key.
MAX_SERIES = 25

#: Series per query with a key.
MAX_SERIES_KEYED = 50

#: Years per query without a key.
MAX_YEARS = 10

#: Years per query with a key.
MAX_YEARS_KEYED = 20

# Throttle keys. BLS counts keyless queries per address and keyed queries per
# key: two quotas, so each has its own daily ledger (one shared ledger would
# hold keyed queries to the keyless count of 25).
_HOST = "api.bls.gov"
_HOST_KEYED = "api.bls.gov-keyed"

# Environment variable holding the registration key.
_ENV_KEY = "BLS_API_KEY"

# Body field (and query parameter) that carries the key.
_KEY_FIELD = "registrationkey"

_USER_AGENT = user_agent(
    "pybls-client", "0.1", "https://github.com/hmorao95/pybls-client"
)

# Statuses retried. A 429 is not: it means the daily quota (or the burst limit)
# is used up, and no short wait resets a daily quota.
_RETRY_STATUSES = frozenset({500, 502, 503, 504})
_HTTP_TOO_MANY = 429
_HTTP_ERROR = 400

# Status of a successful answer.
_OK = "REQUEST_SUCCEEDED"

# A message saying the daily quota is used up ("... the daily threshold for
# total number of requests allocated to the user has been reached").
_QUOTA_MESSAGE = re.compile(r"threshold|daily|quota|too many", re.IGNORECASE)

# A message about the registration key (invalid, expired, not registered).
_KEY_MESSAGE = re.compile(r"\bkey\b|registration|registered", re.IGNORECASE)

_KEY_HINT = (
    "Without a key the API allows 25 queries a day; set BLS_API_KEY to a free "
    "key (https://data.bls.gov/registrationEngine/, renewed once a year) for "
    "500."
)

# A series id: upper-case letters, digits, "_", "-" and "#".
_SERIES_ID = re.compile(r"^[A-Z0-9_#-]+$")

# A BLS period code: a letter and two digits.
_PERIOD = re.compile(r"^([MQSA])(\d{2})$")

# Period codes of annual averages: M13 for monthly series, Q05 for quarterly
# ones, S03 for semiannual ones.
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

_log = package_logger(_PACKAGE)

# Marks the handlers the CLI installs, so a second call replaces them.
_CLI_HANDLER_FLAG = "_pybls_cli_handler"

# The key travels in the POST body, never in a URL, so the HTTP loggers never
# see it. The filter is a safety net: it masks a registered key (and any
# ``registrationkey=<value>``) in every record of the package and HTTP loggers.
_REDACT_FILTER = RedactFilter([_KEY_FIELD]).install(_PACKAGE)


class BLSError(RuntimeError):
    """An error answer from the BLS API."""


# --------------------------------------------------------------------------- #
# Argument parsing
# --------------------------------------------------------------------------- #
def _series_ids(values: object) -> list[str]:
    """
    Parse series ids: one id, a ``,``/``;``/space-separated string, or a list.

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
    Read a year from an int, a date or text such as ``2020`` or ``2020-06``.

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
    Return the current year in UTC.

    Returns:
        int: The year.
    """
    return dt.datetime.now(dt.UTC).year


def _span(start: object, end: object) -> tuple[int, int]:
    """
    Resolve the first and last year of a query.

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
    Split a list into consecutive pieces of at most ``size`` items.

    Args:
        items (Sequence[str]): The items.
        size (int): The largest piece.

    Returns:
        list[list[str]]: The pieces, in order.
    """
    return [list(items[i : i + size]) for i in range(0, len(items), size)]


def _year_spans(first: int, last: int, size: int) -> list[tuple[int, int]]:
    """
    Split a span of years into consecutive spans of at most ``size`` years.

    Args:
        first (int): The first year.
        last (int): The last year.
        size (int): The longest span.

    Returns:
        list[tuple[int, int]]: ``(first, last)`` of each span, in order.
    """
    return [(y, min(y + size - 1, last)) for y in range(first, last + 1, size)]


# --------------------------------------------------------------------------- #
# Answer parsing
# --------------------------------------------------------------------------- #
def _period_date(year: int, period: str) -> tuple[pd.Timestamp | None, str | None]:
    """
    Turn a BLS year and period code into the period's first day and frequency.

    ``M01``-``M12`` are months, ``Q01``-``Q04`` quarters, ``S01``-``S02``
    halves and ``A01`` the year. ``M13``, ``Q05`` and ``S03`` are annual
    averages: they are dated 1 January and have the frequency
    ``annual_average``, so they never share a key with the January, first
    quarter or first half value.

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
    Join an observation's footnotes as ``code: text`` pairs.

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
    Turn one series of an answer into rows.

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
    Sort key of a calculation column: net before percent, then by months.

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
    Build the typed, sorted data frame from observation rows.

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
    Put a data frame into the tidy shape shared with the sibling wrappers.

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
    Drop the private columns and apply the output options.

    Args:
        frame (pd.DataFrame): From :func:`_data_frame`.
        tidy (bool): Return the tidy shape.
        as_polars (bool): Return a polars DataFrame.

    Returns:
        pd.DataFrame | pl.DataFrame: The result.
    """
    out = _to_tidy(frame) if tidy else frame.drop(columns="_latest")
    return _to_polars(out, "pybls-client") if as_polars else out


def _messages(payload: Mapping[str, Any]) -> list[str]:
    """
    Return the messages of an answer as strings.

    Args:
        payload (Mapping[str, Any]): The decoded answer.

    Returns:
        list[str]: The non-empty messages.
    """
    raw = payload.get("message") or []
    items = raw if isinstance(raw, list) else [raw]
    return [str(m).strip() for m in items if str(m).strip()]


def _check(payload: object, what: str) -> dict[str, Any]:
    """
    Raise on an error answer; log the messages of a successful one.

    BLS answers HTTP 200 even when it refuses a query: the ``status`` field
    says ``REQUEST_NOT_PROCESSED`` or ``REQUEST_FAILED`` and ``message`` says
    why. A message about the daily threshold means the quota is used up.

    Args:
        payload (object): The decoded answer.
        what (str): What was asked, for messages.

    Returns:
        dict[str, Any]: The answer.

    Raises:
        QuotaExhausted: If BLS says the daily quota is used up.
        BLSError: For any other refused query or an answer of the wrong shape.
    """
    if not isinstance(payload, dict):
        msg = f"BLS API: unexpected answer for {what}: {str(payload)[:200]!r}"
        raise BLSError(msg)
    messages = _messages(payload)
    text = _REDACT_FILTER.redact(" ".join(messages) or "no message")
    status = payload.get("status")
    if status == _OK:
        for message in messages:
            _log.warning("BLS API: %s", message)
        return payload
    if _QUOTA_MESSAGE.search(text):
        msg = f"BLS API refused {what} ({status}): {text} {_KEY_HINT}"
        raise QuotaExhausted(msg)
    if _KEY_MESSAGE.search(text):
        msg = (
            f"BLS API refused {what} ({status}): {text} Keys must be renewed once "
            "a year at https://data.bls.gov/registrationEngine/."
        )
        raise BLSError(msg)
    msg = f"BLS API refused {what} ({status}): {text}"
    raise BLSError(msg)


def _http_error(resp: requests.Response, what: str) -> None:
    """
    Raise on an HTTP error status.

    Args:
        resp (requests.Response): The final answer.
        what (str): What was asked, for messages.

    Raises:
        QuotaExhausted: On HTTP 429 (too many requests), which is not retried.
        BLSError: On any other status of 400 or more.
    """
    if resp.status_code == _HTTP_TOO_MANY:
        msg = (
            f"BLS API answered HTTP 429 (too many requests) for {what}: the daily "
            "quota or the limit of 50 requests per 10 seconds is used up; not "
            f"retried (BLS may block clients that exceed its limits). {_KEY_HINT}"
        )
        raise QuotaExhausted(msg)
    if resp.status_code >= _HTTP_ERROR:
        detail = _REDACT_FILTER.redact(resp.text.strip()[:200])
        msg = f"BLS API: HTTP {resp.status_code} for {what}: {detail}"
        raise BLSError(msg)


def _text_like(prior: pd.DataFrame, fresh: pd.DataFrame) -> pd.DataFrame:
    """
    Give the stored text columns the fresh frame's ``string`` dtype.

    A CSV is read back as plain objects, and a column that is all missing
    there (no footnote yet, the tidy ``unit``) would make pandas 2 warn when
    the stored and fresh rows are concatenated.

    Args:
        prior (pd.DataFrame): The stored rows.
        fresh (pd.DataFrame): The fresh rows.

    Returns:
        pd.DataFrame: A copy of ``prior`` with matching text dtypes.
    """
    out = prior.copy()
    for col in fresh.columns:
        if col in out.columns and pd.api.types.is_string_dtype(fresh[col].dtype):
            out[col] = out[col].astype("string")
    return out


def _last_date(path: Path) -> pd.Timestamp | None:
    """
    Return the last stored date of the series that lags most in a CSV.

    Annual averages are left out: they are dated 1 January of their year.

    Args:
        path (Path): The CSV.

    Returns:
        pd.Timestamp | None: The earliest of the series' last dates, or
        ``None`` for a missing or empty file.

    Raises:
        ValueError: If the file has no ``series_id`` and ``date`` columns.
    """
    if not path.exists() or not path.stat().st_size:
        return None
    header = pd.read_csv(path, nrows=0).columns
    if not {"series_id", "date"} <= set(header):
        msg = f"{path} has no 'series_id' and 'date' columns; is it a BLS extract?"
        raise ValueError(msg)
    stored = pd.read_csv(path, dtype=str, keep_default_na=False, na_values=[""])
    stored = stored.dropna(subset=["series_id", "date"])
    if stored.empty:
        return None
    dates = pd.to_datetime(stored["date"], format="ISO8601")
    return dates.groupby(stored["series_id"]).max().min()


# --------------------------------------------------------------------------- #
# Client
# --------------------------------------------------------------------------- #
class BLS:
    """
    Client for the BLS Public Data API.

    Construct once and reuse. Requests share one HTTP session and wait on one
    throttle held to :data:`RATE_LIMIT` (no key) or :data:`RATE_LIMIT_KEYED`
    (with a key), shared by every client in the process; the daily quota is
    counted over a rolling 24 hours, on disk, and
    :class:`~wrapkit.http.QuotaExhausted` is raised before a query too many is
    sent. Every call goes to the API; the only memo is the catalog metadata
    of the series seen, kept in memory.

    Args:
        api_key (str | None): Registration key; ``None`` reads
            ``BLS_API_KEY``. Without one the client uses the keyless limits
            (25 series, 10 years and 25 queries a day).
        timeout (float): Seconds to wait for an answer.
        requests_per_second (float | None): Request rate, at most 5 a second
            (the API's 50 per 10 seconds); ``None`` or ``0`` for that rate. A
            faster one raises :class:`~wrapkit.http.RateLimitError`.
        max_retries (int): Retries for 5xx answers and dropped connections
            (a 429 is never retried).
        session (requests.Session | None): Optional pre-built HTTP session,
            used as passed.
    """

    def __init__(
        self,
        api_key: str | None = None,
        timeout: float = 60.0,
        requests_per_second: float | None = None,
        max_retries: int = 3,
        session: requests.Session | None = None,
    ) -> None:
        """
        Set up the client; no request is sent.

        Args:
            api_key (str | None): Registration key, or ``None`` for
                ``BLS_API_KEY``.
            timeout (float): Seconds to wait for an answer.
            requests_per_second (float | None): Request rate, at most the
                limit's; ``None`` for the limit's rate.
            max_retries (int): Retries for 5xx answers and dropped connections.
            session (requests.Session | None): Optional pre-built HTTP session.
        """
        key = (api_key or os.environ.get(_ENV_KEY) or "").strip()
        self.api_key = key or None
        _REDACT_FILTER.register(self.api_key)
        self.timeout = timeout
        self._policy = RetryPolicy(max_retries=max_retries, statuses=_RETRY_STATUSES)
        if session is None:
            session = requests.Session()
            session.headers["User-Agent"] = _USER_AGENT
        self.session = session
        self.limit = RATE_LIMIT_KEYED if self.keyed else RATE_LIMIT
        self._throttle = Throttle(
            requests_per_second,
            _log,
            limit=self.limit,
            key=_HOST_KEYED if self.keyed else _HOST,
        )
        # Catalog metadata of the series seen, by series id (in memory only).
        self._catalog: dict[str, dict[str, Any]] = {}

    def __repr__(self) -> str:
        """
        Describe the client, without its key.

        Returns:
            str: ``BLS(keyed=..., timeout=...)``.
        """
        return f"BLS(keyed={self.keyed!r}, timeout={self.timeout!r})"

    @property
    def keyed(self) -> bool:
        """
        Tell whether the client has a registration key.

        Returns:
            bool: ``True`` with a key.
        """
        return self.api_key is not None

    @property
    def max_series(self) -> int:
        """
        Series per query: 50 with a key, 25 without.

        Returns:
            int: The cap.
        """
        return MAX_SERIES_KEYED if self.keyed else MAX_SERIES

    @property
    def max_years(self) -> int:
        """
        Years per query: 20 with a key, 10 without.

        Returns:
            int: The cap.
        """
        return MAX_YEARS_KEYED if self.keyed else MAX_YEARS

    # ------------------------------------------------------------------ #
    # HTTP
    # ------------------------------------------------------------------ #
    def _post(self, body: dict[str, Any], what: str) -> dict[str, Any]:
        """
        POST one query to :data:`DATA_URL`, retrying transient failures.

        Every attempt waits on the throttle and counts against the daily
        quota. 5xx answers and dropped connections are retried; a numeric
        ``Retry-After`` on a 503 is waited out in full up to the policy's
        ``max_retry_after``. A 429 is not retried.

        Args:
            body (dict[str, Any]): The JSON query, key excluded (it is added
                here).
            what (str): What is asked, for log lines and messages.

        Returns:
            dict[str, Any]: The decoded answer.

        Raises:
            requests.RequestException: The last transport error, once retries
                are used up, or at once when retrying cannot help.
        """
        payload = dict(body)
        if self.api_key:
            payload[_KEY_FIELD] = self.api_key
        policy = self._policy
        attempt = 1
        while True:
            self._throttle.wait()
            try:
                resp = self.session.post(DATA_URL, json=payload, timeout=self.timeout)
            except requests.RequestException as exc:
                retryable = isinstance(exc, RETRY_ERRORS) and not isinstance(
                    exc, requests.exceptions.SSLError
                )
                if attempt > policy.max_retries or not retryable:
                    raise
                reason = type(exc).__name__
                wait = policy.wait(attempt)
            else:
                header = resp.headers.get("Retry-After")
                if (
                    resp.status_code not in policy.statuses
                    or attempt > policy.max_retries
                    or policy.gives_up(resp.status_code, header)
                ):
                    _log.debug("HTTP %s for %s", resp.status_code, what)
                    _http_error(resp, what)
                    return self._json(resp, what)
                reason = f"HTTP {resp.status_code}"
                wait = policy.wait(attempt, resp.status_code, header)
            attempt += 1
            _log.warning(
                "Retrying POST %s in %.1fs (attempt %d/%d): %s",
                what,
                wait,
                attempt,
                policy.max_retries + 1,
                reason,
            )
            time.sleep(wait)

    def _get(self, path: str, what: str) -> dict[str, Any]:
        """
        GET one path below :data:`BASE_URL`.

        Args:
            path (str): The path, such as ``surveys``.
            what (str): What is asked, for log lines and messages.

        Returns:
            dict[str, Any]: The decoded, checked answer.
        """
        resp = get_with_retries(
            self.session,
            f"{BASE_URL}{path}",
            policy=self._policy,
            throttle=self._throttle,
            logger=_log,
            label=what,
            timeout=self.timeout,
        )
        _http_error(resp, what)
        return _check(self._json(resp, what), what)

    @staticmethod
    def _json(resp: requests.Response, what: str) -> dict[str, Any]:
        """
        Decode a JSON answer.

        Args:
            resp (requests.Response): The answer.
            what (str): What was asked, for messages.

        Returns:
            dict[str, Any]: The decoded answer (checked later).

        Raises:
            BLSError: If the answer is not JSON.
        """
        try:
            payload: dict[str, Any] = resp.json()
        except ValueError as exc:
            msg = f"BLS API answered something that is not JSON for {what}: {resp.text.strip()[:120]!r}"
            raise BLSError(msg) from exc
        return payload

    def _need_key(self, feature: str) -> None:
        """
        Refuse a feature that needs a registration key when there is none.

        Args:
            feature (str): The feature, for the message.

        Raises:
            ValueError: If the client has no key.
        """
        if not self.keyed:
            msg = f"{feature} needs a registration key: set {_ENV_KEY} (free, https://data.bls.gov/registrationEngine/)."
            raise ValueError(msg)

    # ------------------------------------------------------------------ #
    # Data
    # ------------------------------------------------------------------ #
    def _fetch(
        self,
        series: object,
        start: object = None,
        end: object = None,
        *,
        calculations: bool = False,
        annual_average: bool = False,
        catalog: bool = False,
    ) -> pd.DataFrame:
        """
        Fetch observations, one query per chunk of series and years.

        Args:
            series (object): Series ids.
            start (object): First year.
            end (object): Last year.
            calculations (bool): Ask for net and percent changes.
            annual_average (bool): Ask for annual averages.
            catalog (bool): Ask for catalog metadata (kept in memory).

        Returns:
            pd.DataFrame: From :func:`_data_frame`.

        Raises:
            QuotaExhausted: If the daily quota runs out; the message says how
                many queries were sent.
        """
        ids = _series_ids(series)
        if calculations:
            self._need_key("calculations")
        if annual_average:
            self._need_key("annual_average")
        if catalog:
            self._need_key("catalog")
        first, last = _span(start, end)
        flags = {
            "catalog": catalog,
            "calculations": calculations,
            "annualaverage": annual_average,
        }
        jobs = [
            (chunk, span)
            for chunk in _chunks(ids, self.max_series)
            for span in _year_spans(first, last, self.max_years)
        ]
        _log.info(
            "BLS data: %d series, %d-%d, %d queries", len(ids), first, last, len(jobs)
        )
        rows: list[dict[str, Any]] = []
        for done, (chunk, (y0, y1)) in enumerate(jobs):
            body: dict[str, Any] = {
                "seriesid": chunk,
                "startyear": str(y0),
                "endyear": str(y1),
            }
            body.update({k: True for k, on in flags.items() if on})
            what = f"{len(chunk)} series {y0}-{y1}"
            try:
                payload = _check(self._post(body, what), what)
            except QuotaExhausted as exc:
                msg = f"{exc} ({done} of {len(jobs)} queries of this call were sent.)"
                raise QuotaExhausted(msg) from exc
            for item in (payload.get("Results") or {}).get("series") or []:
                if isinstance(item.get("catalog"), dict):
                    self._catalog[str(item.get("seriesID"))] = item["catalog"]
                rows.extend(_observation_rows(item))
        return _data_frame(rows)

    def _pandas(self, series: object, options: Mapping[str, Any]) -> pd.DataFrame:
        """
        Fetch observations as a pandas frame, for the writers and updates.

        Args:
            series (object): Series ids.
            options (Mapping[str, Any]): :meth:`get_data` arguments;
                ``as_polars`` is ignored.

        Returns:
            pd.DataFrame: The result of :meth:`get_data` in pandas.
        """
        kwargs = {k: v for k, v in options.items() if k not in {"as_polars", "tidy"}}
        frame = self._fetch(series, **kwargs)
        return _to_tidy(frame) if options.get("tidy") else frame.drop(columns="_latest")

    @overload
    def get_data(
        self,
        series: object,
        start: object = ...,
        end: object = ...,
        *,
        calculations: bool = ...,
        annual_average: bool = ...,
        catalog: bool = ...,
        tidy: bool = ...,
        as_polars: Literal[False] = ...,
    ) -> pd.DataFrame: ...

    @overload
    def get_data(
        self,
        series: object,
        start: object = ...,
        end: object = ...,
        *,
        calculations: bool = ...,
        annual_average: bool = ...,
        catalog: bool = ...,
        tidy: bool = ...,
        as_polars: Literal[True],
    ) -> pl.DataFrame: ...

    def get_data(
        self,
        series: object,
        start: object = None,
        end: object = None,
        *,
        calculations: bool = False,
        annual_average: bool = False,
        catalog: bool = False,
        tidy: bool = False,
        as_polars: bool = False,
    ) -> pd.DataFrame | pl.DataFrame:
        """
        Fetch the observations of one or more series.

        The query is split into chunks of :attr:`max_series` series and
        :attr:`max_years` years; each chunk is one query against the daily
        quota (100 series over 30 years without a key: 4 x 3 = 12 queries).
        Series BLS does not know, and years without data, add no rows (BLS's
        message is logged as a warning).

        Args:
            series (object): Series ids: one, a list, or a string separated by
                ``,``, ``;`` or spaces.
            start (object): First year (an int, ``"2015"``, ``"2015-06"`` or a
                date); ``None`` for two years before ``end``.
            end (object): Last year; ``None`` for the current year.
            calculations (bool): Add net and percent changes over 1, 3, 6 and
                12 months (``net_change_1`` ... ``pct_change_12``), where BLS
                computes them. Needs a key.
            annual_average (bool): Add annual averages (period ``M13``, ``Q05``
                or ``S03``, frequency ``annual_average``). Needs a key.
            catalog (bool): Also fetch the series' catalog metadata in the
                same queries, for :meth:`catalog`. Needs a key.
            tidy (bool): Return the tidy shape shared with the sibling
                wrappers: ``date``, ``series_id``, ``frequency``, ``value``,
                ``unit`` (missing: the data API reports none) and
                ``footnotes``.
            as_polars (bool): Return a polars DataFrame (needs the ``polars``
                extra).

        Returns:
            pd.DataFrame | pl.DataFrame: One row per observation: ``date``
            (first day of the period), ``series_id``, ``frequency``,
            ``year``, ``period`` (BLS code), ``period_name``, ``value``,
            ``footnotes`` (``code: text`` pairs joined by ``"; "``, such as
            ``P: preliminary``) and any calculation columns; sorted by series,
            year and period.
        """
        frame = self._fetch(
            series,
            start,
            end,
            calculations=calculations,
            annual_average=annual_average,
            catalog=catalog,
        )
        return _finish(frame, tidy=tidy, as_polars=as_polars)

    @overload
    def latest(
        self, series: object, *, tidy: bool = ..., as_polars: Literal[False] = ...
    ) -> pd.DataFrame: ...

    @overload
    def latest(
        self, series: object, *, tidy: bool = ..., as_polars: Literal[True]
    ) -> pl.DataFrame: ...

    def latest(
        self, series: object, *, tidy: bool = False, as_polars: bool = False
    ) -> pd.DataFrame | pl.DataFrame:
        """
        Return the latest observation of each series.

        Asks for the last three years in as few queries as the series cap
        allows (one query per 25 or 50 series) and keeps the row BLS flags as
        the latest; a series without that flag keeps its last non-average
        observation. A series with nothing in those three years is left out.

        Args:
            series (object): Series ids, as in :meth:`get_data`.
            tidy (bool): Return the tidy shape.
            as_polars (bool): Return a polars DataFrame.

        Returns:
            pd.DataFrame | pl.DataFrame: One row per series, in the shape of
            :meth:`get_data`.
        """
        frame = self._fetch(series)
        regular = frame[frame["frequency"] != "annual_average"]
        flagged = regular[regular["_latest"]].drop_duplicates("series_id", keep="last")
        rest = regular[~regular["series_id"].isin(flagged["series_id"])]
        fallback = rest.sort_values(["series_id", "date"]).drop_duplicates(
            "series_id", keep="last"
        )
        picked = pd.concat([flagged, fallback]).sort_values("series_id")
        return _finish(picked.reset_index(drop=True), tidy=tidy, as_polars=as_polars)

    # ------------------------------------------------------------------ #
    # Metadata
    # ------------------------------------------------------------------ #
    def catalog(self, series: object) -> pd.DataFrame:
        """
        Return the catalog metadata of series (title, survey, area, ...).

        Series seen with ``catalog=True`` are answered from memory; the rest
        are fetched with the current year only, one query per
        :attr:`max_series` series. BLS keeps catalog data for some surveys
        only; a series without it has a row of missing values. Needs a key.

        Args:
            series (object): Series ids, as in :meth:`get_data`.

        Returns:
            pd.DataFrame: ``series_id`` then one column per catalog field
            (``series_title``, ``survey_name``, ``seasonality``, ...), as text.
        """
        self._need_key("catalog")
        ids = _series_ids(series)
        missing = [s for s in ids if s not in self._catalog]
        if missing:
            year = _this_year()
            self._fetch(missing, year, year, catalog=True)
        rows = [{**self._catalog.get(s, {}), "series_id": s} for s in ids]
        frame = pd.DataFrame(rows)
        columns = ["series_id", *(c for c in frame.columns if c != "series_id")]
        return frame[columns].astype("string")

    def surveys(self, survey: str | None = None) -> pd.DataFrame:
        """
        List the BLS surveys, or describe one.

        Each call is one request (it counts against the daily quota).

        Args:
            survey (str | None): A survey abbreviation (``CU``, ``LN``, ...);
                ``None`` lists them all.

        Returns:
            pd.DataFrame: ``survey_abbreviation`` and ``survey_name`` (and,
            for one survey, the further fields BLS gives).
        """
        path = "surveys" if survey is None else f"surveys/{str(survey).strip().upper()}"
        payload = self._get(path, path)
        results = payload.get("Results") or {}
        items = results.get("survey") if isinstance(results, dict) else results
        if isinstance(items, dict):
            items = [items]
        frame = pd.DataFrame(items or [], columns=None)
        if frame.empty:
            return pd.DataFrame(
                columns=["survey_abbreviation", "survey_name"], dtype="string"
            )
        return frame.astype("string")

    # ------------------------------------------------------------------ #
    # Export
    # ------------------------------------------------------------------ #
    def _write(
        self,
        path: str | Path,
        fmt: Literal["csv", "excel", "parquet", "json"],
        series: object,
        **kwargs: Any,
    ) -> Path:
        """
        Fetch observations and write them to a file.

        Args:
            path (str | Path): Destination.
            fmt (Literal["csv", "excel", "parquet", "json"]): File format.
            series (object): Series ids.
            **kwargs (Any): Further :meth:`get_data` arguments.

        Returns:
            Path: The path written.
        """
        frame = self._pandas(series, kwargs)
        written = write_frame(frame, path, fmt)
        _log.info("Wrote %d rows to %s", len(frame), written)
        return written

    def to_csv(self, path: str | Path, series: object, **kwargs: Any) -> Path:
        """
        Fetch observations and write them to a CSV file.

        Args:
            path (str | Path): Destination.
            series (object): Series ids.
            **kwargs (Any): Further :meth:`get_data` arguments (``start``,
                ``end``, ``tidy``, ...).

        Returns:
            Path: The path written.
        """
        return self._write(path, "csv", series, **kwargs)

    def to_excel(self, path: str | Path, series: object, **kwargs: Any) -> Path:
        """
        Fetch observations and write them to an Excel workbook.

        Args:
            path (str | Path): Destination ``.xlsx``.
            series (object): Series ids.
            **kwargs (Any): Further :meth:`get_data` arguments.

        Returns:
            Path: The path written.
        """
        return self._write(path, "excel", series, **kwargs)

    def to_parquet(self, path: str | Path, series: object, **kwargs: Any) -> Path:
        """
        Fetch observations and write them to a Parquet file.

        Args:
            path (str | Path): Destination ``.parquet``.
            series (object): Series ids.
            **kwargs (Any): Further :meth:`get_data` arguments.

        Returns:
            Path: The path written.
        """
        return self._write(path, "parquet", series, **kwargs)

    def to_json(self, path: str | Path, series: object, **kwargs: Any) -> Path:
        """
        Fetch observations and write them to a JSON file (one record per row).

        Args:
            path (str | Path): Destination ``.json``.
            series (object): Series ids.
            **kwargs (Any): Further :meth:`get_data` arguments.

        Returns:
            Path: The path written.
        """
        return self._write(path, "json", series, **kwargs)

    # ------------------------------------------------------------------ #
    # Incremental update
    # ------------------------------------------------------------------ #
    @staticmethod
    def _keys(frame: pd.DataFrame, *, tidy: bool) -> tuple[list[str], list[str]]:
        """
        Return the key and compared columns of an extract.

        The default shape is keyed by series, year and period; the tidy shape
        by series, frequency and date. The value, the footnotes (a revision
        often drops a ``P: preliminary`` note) and any calculation columns are
        compared.

        Args:
            frame (pd.DataFrame): A fetched frame.
            tidy (bool): Whether it is in the tidy shape.

        Returns:
            tuple[list[str], list[str]]: The key columns and the compared
            columns (numeric ones first, ``footnotes`` last).
        """
        if tidy:
            return [*_TIDY_DIMS, "date"], ["value", "footnotes"]
        calcs = [
            c for c in frame.columns if c.startswith(tuple(_CALCULATIONS.values()))
        ]
        return ["series_id", "year", "period"], ["value", *calcs, "footnotes"]

    def new_observations(
        self,
        existing: pd.DataFrame | str | Path,
        series: object,
        *,
        include_revisions: bool = True,
        **kwargs: Any,
    ) -> pd.DataFrame:
        """
        Fetch only the observations missing from an already-extracted set.

        The file-free building block behind :meth:`update_csv`: fetches with
        :meth:`get_data` and returns the rows whose key is not in ``existing``,
        plus, with ``include_revisions``, rows whose value or footnotes have
        changed. Pass the same ``tidy`` setting as the extract.

        Args:
            existing (pd.DataFrame | str | Path): The prior extract, or a path
                to its CSV (a missing file counts as empty).
            series (object): Series ids.
            include_revisions (bool): Also return revised rows.
            **kwargs (Any): Further :meth:`get_data` arguments (``start``,
                ``end``, ``tidy``, ...).

        Returns:
            pd.DataFrame: The new (and revised) rows.
        """
        tidy = bool(kwargs.get("tidy"))
        fresh = self._pandas(series, kwargs)
        keys, values = self._keys(fresh, tidy=tidy)
        prior = read_existing(existing, fresh, values[:-1], text_cols=["period"])
        new = select_new(
            fresh, prior, keys, values, include_revisions=include_revisions
        )
        _log.info("%d new/revised observations versus the existing extract", len(new))
        return new

    def update_csv(
        self,
        path: str | Path,
        series: object,
        lookback_years: int = 5,
        **kwargs: Any,
    ) -> pd.DataFrame:
        """
        Incrementally update a CSV with new and revised observations.

        On the first run the whole extract is written (from ``start``, or the
        last three years). Later runs re-fetch the last ``lookback_years``
        years up to the last stored date of the series that lags most (BLS
        revises seasonally adjusted data for up to five years each year), so
        a five-year look-back is one query per series chunk with or without a
        key. New rows are appended, changed values and footnotes overwrite
        stale ones, and stored history is kept. Use the same series and
        options on every run.

        Args:
            path (str | Path): CSV to create or update in place.
            series (object): Series ids.
            lookback_years (int): Years re-fetched, counting the year of the
                last stored date.
            **kwargs (Any): Further :meth:`get_data` arguments (``start``,
                ``end``, ``tidy``, ``calculations``, ...). An explicit
                ``start`` overrides the look-back.

        Returns:
            pd.DataFrame: The rows newly added or revised; empty when the file
            was already up to date.
        """
        path = Path(path)
        options = dict(kwargs)
        tidy = bool(options.get("tidy"))
        if options.get("start") is None and (last := _last_date(path)) is not None:
            options["start"] = last.year - max(1, int(lookback_years)) + 1
        fresh = self._pandas(series, options)
        keys, values = self._keys(fresh, tidy=tidy)
        prior = read_existing(path, fresh, values[:-1], text_cols=["period"])
        if prior.empty:
            if fresh.empty:
                _log.info("No data fetched; %s not written", path)
                return fresh
            write_frame(fresh, path, "csv")
            _log.info("Created %s with %d rows", path, len(fresh))
            return fresh
        delta = select_new(fresh, prior, keys, values)
        if delta.empty:
            _log.info("%s is already up to date", path)
            return delta
        sort = [*_TIDY_DIMS, "date"] if tidy else keys
        combined = upsert(
            _text_like(prior, fresh), fresh, keys, sort, numeric_cols=["year"]
        )
        write_frame(combined, path, "csv")
        _log.info(
            "Upserted %d new/revised rows into %s (%d rows total)",
            len(delta),
            path,
            len(combined),
        )
        return delta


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
    Command-line facade over :class:`BLS`, exposed through python-fire.

    Each method becomes a subcommand. Tables are returned as text; with
    ``--out`` the result is written instead (the suffix picks CSV, Excel,
    Parquet or JSON) and a bare filename goes into ``outputs/``. Several
    series ids are separated by ``,``. The key is read from ``BLS_API_KEY``,
    never from a flag (flags end up in shell histories).
    """

    def __init__(self, log_level: str = "WARNING", log_file: str | None = None) -> None:
        """
        Set up CLI logging and a default :class:`BLS` client.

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
        Render a frame as text, or write it to ``out``.

        Args:
            frame (pd.DataFrame): The result.
            out (str | None): Destination; the suffix picks the format.

        Returns:
            str: The table, or a status line naming the file written.
        """
        if out:
            written = write_frame(frame, resolve_out(out))
            return f"Wrote {len(frame):,} rows -> {written}"
        return frame.to_string(index=False)

    def data(
        self,
        series: str,
        start: str | None = None,
        end: str | None = None,
        calculations: bool = False,  # ruff: ignore[boolean-type-hint-positional-argument, boolean-default-value-positional-argument] - a Fire flag
        annual_average: bool = False,  # ruff: ignore[boolean-type-hint-positional-argument, boolean-default-value-positional-argument] - a Fire flag
        tidy: bool = False,  # ruff: ignore[boolean-type-hint-positional-argument, boolean-default-value-positional-argument] - a Fire flag
        out: str | None = None,
    ) -> str:
        """
        Fetch the observations of one or more series.

        Args:
            series (str): Series ids, separated by ``,``.
            start (str | None): First year; the last three years by default.
            end (str | None): Last year; the current year by default.
            calculations (bool): Add net and percent changes (needs a key).
            annual_average (bool): Add annual averages (needs a key).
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
        tidy: bool = False,  # ruff: ignore[boolean-type-hint-positional-argument, boolean-default-value-positional-argument] - a Fire flag
        out: str | None = None,
    ) -> str:
        """
        Show the latest observation of each series.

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
        Show the catalog metadata of series (needs a key).

        Args:
            series (str): Series ids, separated by ``,``.
            out (str | None): Write to this file instead.

        Returns:
            str: The table or a status line.
        """
        return self._show(self._bls.catalog(series), out)

    def surveys(self, survey: str | None = None, out: str | None = None) -> str:
        """
        List the BLS surveys, or describe one.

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
        calculations: bool = False,  # ruff: ignore[boolean-type-hint-positional-argument, boolean-default-value-positional-argument] - a Fire flag
        tidy: bool = False,  # ruff: ignore[boolean-type-hint-positional-argument, boolean-default-value-positional-argument] - a Fire flag
    ) -> str:
        """
        Incrementally update a CSV and report the row count.

        Args:
            path (str): CSV to create or update; a bare name goes to ``outputs/``.
            series (str): Series ids, separated by ``,``.
            start (str | None): First year on the initial run.
            lookback_years (int): Years re-fetched on later runs.
            calculations (bool): Add net and percent changes (needs a key).
            tidy (bool): Keep the CSV in the tidy long shape.

        Returns:
            str: A status line with the number of rows added or revised.
        """
        path = resolve_out(path)
        kwargs: dict[str, Any] = {"tidy": tidy, "calculations": calculations}
        if start and not Path(path).exists():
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
    Run the Fire-generated command-line interface.

    An expected error (bad series id or year, missing key for a keyed
    feature, quota used up, BLS error, HTTP failure) prints a concise
    ``Error: ...`` message on stderr and exits with code 1; the traceback
    goes to the log.
    """
    run(
        _Cli,
        name="pybls-client",
        logger=_log,
        expected=(ValueError, RuntimeError, requests.RequestException),
        bool_flags=_BOOL_FLAGS,
    )


if __name__ == "__main__":
    main()
