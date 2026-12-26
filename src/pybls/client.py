"""
This module provides the client for the U.S. Bureau of Labor Statistics (BLS) Public Data API.

BLS serves its time series (CPI, employment, unemployment, wages, prices,
productivity and more) through the Public Data API rooted at
``https://api.bls.gov/publicAPI/v2/``. Data come from one endpoint,
``timeseries/data/``, which takes a JSON POST with a list of series ids, a
start year and an end year, plus optional flags for catalog metadata, net and
percent changes and annual figures (those three need a registration key).

The API caps every query: without a key (version 1 limits) 25 series and
10 years per query and 25 queries a day; with a free key (``BLS_API_KEY``)
50 series, 20 years and 500 queries a day. Both allow 50 requests per 10
seconds. :class:`BLS` hides that behind a small, typed client:

  * :meth:`BLS.get_data` fetches any number of series over any span of years,
    splitting the request into chunks of the per-query series and year caps
    (each chunk is one counted query) and returning one frame with a ``date``
    parsed from the BLS period code (``M01``-``M12``, ``M13`` annual figure,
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

This is the only module of the package that makes HTTP requests.

Data source (key optional, free):
    https://www.bls.gov/developers/

Example:
    >>> from pybls import BLS
    >>> bls = BLS()  # reads BLS_API_KEY from the environment, if set
    >>> bls.get_data(["CUUR0000SA0", "LNS14000000"], start=2015)
    >>> bls.latest("CUUR0000SA0")
"""

from __future__ import annotations  # For postponed evaluation of annotations

import contextlib  # For trying a snapshot's other split of a request
import os  # For the BLS_API_KEY environment variable
import re  # For recognising the API's quota messages
import time  # For counting the queries of the last 24 hours
from pathlib import Path  # For the output file paths
from typing import TYPE_CHECKING, Any, Literal, overload, override  # For type hints

import pandas as pd  # For the DataFrames the client returns

# Shared plumbing of the wrappers (client base, logging, throttle, retries,
# CLI, frames).
from wrapkit.client import BaseClient  # For the shared client base
from wrapkit.http import QuotaExhausted, RateLimit, RetryPolicy  # For quota and retries
from wrapkit.incremental import (
    read_existing,  # For reading an earlier extract
    select_new,  # For picking new and revised rows
    update_frame,  # For the shared CSV update
)
from wrapkit.io import write_frame  # For the CSV/Excel/Parquet/JSON writers
from wrapkit.log import RedactFilter, package_logger  # For key redaction and the logger
from wrapkit.snapshot import SnapshotMiss  # For a query a replayed snapshot lacks

from pybls.arguments import (
    _queries,  # For splitting a request into queries
    _series_ids,  # For splitting series ids
    _span,  # For the requested year span
    _this_year,  # For the current year
)
from pybls.exceptions import BLSError  # For the API error type
from pybls.incremental import _held  # For the series and dates a CSV holds
from pybls.parsing import (
    _CALCULATIONS,  # For the calculation columns
    _TIDY_DIMS,  # For the tidy dimension columns
    _data_frame,  # For the default data frame
    _finish,  # For the opt-in output options
    _observation_rows,  # For the observation rows
    _to_tidy,  # For the tidy shape
)

if TYPE_CHECKING:
    # Imported only for type checking; these names are used purely in annotations.
    from collections.abc import Mapping  # For the mapping argument types

    # polars is an optional extra, imported lazily at runtime (as_polars).
    import polars as pl  # For the polars return type
    import requests  # For the session and response types

    from pybls.incremental import _Held  # For the type of what a CSV holds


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

# A generous time for one query, in seconds, for telling which of the queries
# counted now leave the last 24 hours while a call runs.
_QUERY_TIME = 5.0

# Environment variable holding the registration key.
_ENV_KEY = "BLS_API_KEY"

# Body field (and query parameter) that carries the key.
_KEY_FIELD = "registrationkey"

# Statuses retried. A 429 is not: it means the daily quota (or the burst limit)
# is used up, and no short wait resets a daily quota.
_RETRY_STATUSES = frozenset({500, 502, 503, 504})

# Retries of 5xx answers and dropped connections; the ``max_retries`` argument
# sets their number.
_RETRY_POLICY = RetryPolicy(statuses=_RETRY_STATUSES)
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


_log = package_logger(_PACKAGE)


# The key travels in the POST body, never in a URL, so the HTTP loggers never
# see it. The filter is a safety net: it masks a registered key (and any
# ``registrationkey=<value>``) in every record of the package and HTTP loggers,
# and in the messages the module's error helpers build. (BaseClient installs
# and fills a filter of its own for the same logger and parameter.)
_REDACT_FILTER = RedactFilter([_KEY_FIELD]).install(_PACKAGE)


def _messages(payload: Mapping[str, Any]) -> list[str]:
    """
    This function returns the messages of an answer as strings.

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
    This function raises on an error answer; logs the messages of a successful one.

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
    This function raises on an HTTP error status.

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


# --------------------------------------------------------------------------- #
# Client
# --------------------------------------------------------------------------- #
class BLS(BaseClient):
    """
    This class is a client for the BLS Public Data API.

    Construct once and reuse. Requests share one HTTP session and wait on one
    throttle held to :data:`RATE_LIMIT` (no key) or :data:`RATE_LIMIT_KEYED`
    (with a key), shared by every client in the process; the daily quota is
    counted over a rolling 24 hours, on disk, and
    :class:`~wrapkit.http.QuotaExhausted` is raised before a query too many is
    sent. Every call goes to the API; the only memo is the catalog metadata
    of the series seen, kept in memory. The session, User-Agent, timeout,
    throttle, retries and key masking come from
    :class:`wrapkit.client.BaseClient`.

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
            used as passed (one with its own User-Agent keeps it).
    """

    distribution = "pyusbls-client"
    project_url = "https://github.com/hmorao95/pyusbls-client"
    default_base_url = BASE_URL
    default_timeout = 60.0
    retry_policy = _RETRY_POLICY
    logger = _log
    error_class = BLSError
    key_env = _ENV_KEY
    key_params = (_KEY_FIELD,)
    # A session passed in with its own User-Agent keeps it, as it always has;
    # the client's User-Agent replaces only the stock ``python-requests`` one.
    force_user_agent = False
    # Answers are decoded as requests decides (their charset, else a guess),
    # as before.
    response_encoding = None
    # The limit and the throttle key depend on the key: see _rate_limit and
    # _throttle_key.

    def __init__(
        self,
        api_key: str | None = None,
        timeout: float = 60.0,
        requests_per_second: float | None = None,
        max_retries: int = 3,
        session: requests.Session | None = None,
    ) -> None:
        """
        This method sets up the client; no request is sent.

        Args:
            api_key (str | None): Registration key, or ``None`` for
                ``BLS_API_KEY``.
            timeout (float): Seconds to wait for an answer.
            requests_per_second (float | None): Request rate, at most the
                limit's; ``None`` for the limit's rate.
            max_retries (int): Retries for 5xx answers and dropped connections.
            session (requests.Session | None): Optional pre-built HTTP session.
        """
        # BaseClient resolves the key (_resolve_key), registers it for masking,
        # picks the limit and the throttle key by it (_rate_limit,
        # _throttle_key) and owns the session and the throttle.
        super().__init__(
            api_key=api_key,
            timeout=timeout,
            requests_per_second=requests_per_second,
            max_retries=max_retries,
            session=session,
        )
        _REDACT_FILTER.register(self.api_key)
        self.limit = self._rate_limit()
        # Catalog metadata of the series seen, by series id (in memory only).
        self._catalog: dict[str, dict[str, Any]] = {}

    @override
    def _resolve_key(self, api_key: str | None) -> str | None:
        """
        This method returns the key: ``api_key``, else ``BLS_API_KEY``, stripped.

        An empty ``api_key`` falls back to the environment too, and a blank
        key means none.

        Args:
            api_key (str | None): The ``api_key`` argument.

        Returns:
            str | None: The key, or ``None`` for none.
        """
        return (api_key or os.environ.get(_ENV_KEY) or "").strip() or None

    @override
    def _rate_limit(self) -> RateLimit:
        """
        This method returns the limit for this client: the keyed one with a key.

        Returns:
            RateLimit: :data:`RATE_LIMIT_KEYED` or :data:`RATE_LIMIT`.
        """
        return RATE_LIMIT_KEYED if self.keyed else RATE_LIMIT

    @override
    def _throttle_key(self) -> str:
        """
        This method returns the key the throttle shares its history (and daily ledger) under.

        BLS counts keyless queries per address and keyed ones per key, so the
        two have separate quotas. The name says which, never the key itself.

        Returns:
            str: ``"api.bls.gov-keyed"`` with a key, else ``"api.bls.gov"``.
        """
        return _HOST_KEYED if self.keyed else _HOST

    @override
    def _repr_fields(self) -> dict[str, object]:
        """
        This method returns what ``repr`` shows: ``BLS(keyed=..., timeout=...)``.

        Returns:
            dict[str, object]: ``keyed`` and ``timeout``, never the key.
        """
        return {"keyed": self.keyed, "timeout": self.timeout}

    @property
    def api_key(self) -> str | None:
        """
        This method returns the registration key, or ``None`` without one.

        Returns:
            str | None: The key.
        """
        return self._api_key

    @property
    def keyed(self) -> bool:
        """
        This method tells whether the client has a registration key.

        Returns:
            bool: ``True`` with a key.
        """
        return self.api_key is not None

    @property
    def max_series(self) -> int:
        """
        This method returns the series per query: 50 with a key, 25 without.

        Returns:
            int: The cap.
        """
        return MAX_SERIES_KEYED if self.keyed else MAX_SERIES

    @property
    def max_years(self) -> int:
        """
        This method returns the years per query: 20 with a key, 10 without.

        Returns:
            int: The cap.
        """
        return MAX_YEARS_KEYED if self.keyed else MAX_YEARS

    # ------------------------------------------------------------------ #
    # HTTP
    # ------------------------------------------------------------------ #
    @override
    def _check(self, resp: requests.Response, label: str) -> None:
        """
        This method raises on an HTTP error status.

        BLS reports a refused query in the body of an HTTP 200 answer; the
        data methods read that with the module's ``_check``.

        Args:
            resp (requests.Response): The final answer.
            label (str): What was asked, for messages.

        Raises:
            QuotaExhausted: On HTTP 429 (too many requests), which is not
                retried.
            BLSError: On any other status of 400 or more.
        """  # ruff: ignore[extraneous-docstring-exception] - raised by _http_error
        _http_error(resp, label)

    @override
    def _decode_json(self, resp: requests.Response, label: str) -> dict[str, Any]:
        """
        This method decodes a JSON answer.

        Args:
            resp (requests.Response): The answer.
            label (str): What was asked, for messages.

        Returns:
            dict[str, Any]: The decoded answer (checked later).

        Raises:
            BLSError: If the answer is not JSON.
        """
        try:
            payload: dict[str, Any] = resp.json()
        except ValueError as exc:
            msg = f"BLS API answered something that is not JSON for {label}: {resp.text.strip()[:120]!r}"
            raise BLSError(msg) from exc
        return payload

    def _post(self, body: dict[str, Any], what: str) -> dict[str, Any]:
        """
        This method POSTs one query to :data:`DATA_URL`, retrying transient failures.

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
        """
        payload = dict(body)
        if self.api_key:
            payload[_KEY_FIELD] = self.api_key
        # BaseClient's _send waits on the throttle, retries and runs _check;
        # the request line it logs leaves the body (and so the key) out.
        resp = self._send("POST", DATA_URL, json=payload, label=what)
        return self._decode_json(resp, what)

    def _get(self, path: str, what: str) -> dict[str, Any]:
        """
        This method GETs one path below :data:`BASE_URL`.

        Args:
            path (str): The path, such as ``surveys``.
            what (str): What is asked, for log lines and messages.

        Returns:
            dict[str, Any]: The decoded, checked answer.
        """
        resp = self._send("GET", path, label=what)
        return _check(self._decode_json(resp, what), what)

    def _need_key(self, feature: str) -> None:
        """
        This method refuses a feature that needs a registration key when there is none.

        A replayed snapshot needs no key: nothing is sent.

        Args:
            feature (str): The feature, for the message.

        Raises:
            ValueError: If the client has no key.
        """
        if not self.keyed and not self._replaying:
            msg = f"{feature} needs a registration key: set {_ENV_KEY} (free, https://data.bls.gov/registrationEngine/)."
            raise ValueError(msg)

    def _need_quota(self, needed: int) -> None:
        """
        This method refuses a call that the daily quota cannot complete, before it sends anything.

        The answers of a call that stops half way are lost, so sending the
        queries that are left would only use them up. Queries that leave the
        last 24 hours while the call runs do not count: a job that runs at the
        same hour every day may use more than half of the quota.

        Args:
            needed (int): The queries of the call.

        Raises:
            QuotaExhausted: If more queries are needed than a day allows, or
                than are left of the last 24 hours. With none left, the
                throttle raises its own error at the first query.
        """
        allowed = self.limit.per_day
        if self._replaying or allowed is None:
            return
        # wrapkit has no public count of the queries sent; without this one only
        # the daily limit is compared here, and the throttle counts the rest.
        times = getattr(getattr(self._throttle, "_ledger", None), "times", ())
        now, day = time.time(), 86400.0
        done = now + needed * _QUERY_TIME
        sent = sorted(t for t in times if t + day > done)
        left = allowed - len(sent)
        if needed > allowed:
            room = f"{allowed} are allowed in 24 hours"
            advice = "Ask for fewer series or years."
        elif 0 < left < needed:
            room = f"{left} are left of the {allowed} allowed in 24 hours"
            hours = (sent[needed - left - 1] + day - now) / 3600
            advice = f"Ask for fewer series or years, or again in {hours:.1f} h."
        else:
            return
        hint = "" if self.keyed else f" {_KEY_HINT}"
        msg = (
            f"{needed} queries are needed and {room}. {advice}{hint} "
            f"(0 of {needed} queries of this call were sent.)"
        )
        raise QuotaExhausted(msg)

    # ------------------------------------------------------------------ #
    # Data
    # ------------------------------------------------------------------ #
    def _fetch(
        self,
        series: object,
        start: object = None,
        end: object = None,
        *,
        starts: Mapping[str, int] | None = None,
        calculations: bool = False,
        annual_average: bool = False,
        catalog: bool = False,
    ) -> pd.DataFrame:
        """
        This method fetches observations, one query per chunk of series and years.

        Args:
            series (object): Series ids.
            start (object): First year.
            end (object): Last year.
            starts (Mapping[str, int] | None): First year of single series,
                instead of ``start``.
            calculations (bool): Ask for net and percent changes.
            annual_average (bool): Ask for annual figures.
            catalog (bool): Ask for catalog metadata (kept in memory).

        Returns:
            pd.DataFrame: From :func:`_data_frame`.

        Raises:
            SnapshotMiss: If a replayed snapshot does not hold the request.
        """
        ids = _series_ids(series)
        if calculations:
            self._need_key("calculations")
        if annual_average:
            self._need_key("annual_average")
        if catalog:
            self._need_key("catalog")
        # The series by the years asked for: one group unless ``starts`` is given.
        windows: dict[tuple[int, int], list[str]] = {}
        for sid in ids:
            window = _span((starts or {}).get(sid, start), end)
            windows.setdefault(window, []).append(sid)
        flags = {
            "catalog": catalog,
            "calculations": calculations,
            "annualaverage": annual_average,
        }
        jobs = _queries(windows, self.max_series, self.max_years)
        _log.info(
            "BLS data: %d series, %d-%d, %d queries",
            len(ids),
            min(first for first, _ in windows),
            max(last for _, last in windows),
            len(jobs),
        )
        self._need_quota(len(jobs))
        try:
            return _data_frame(self._answers(jobs, flags))
        except SnapshotMiss:
            # Raised by a replay only. A snapshot recorded with a key holds the
            # request in larger queries than a client without one asks for, and
            # the other way round: try the other caps before giving up.
            caps = (
                (MAX_SERIES, MAX_YEARS)
                if self.keyed
                else (MAX_SERIES_KEYED, MAX_YEARS_KEYED)
            )
            with contextlib.suppress(SnapshotMiss):
                return _data_frame(self._answers(_queries(windows, *caps), flags))
            raise

    def _answers(
        self, jobs: list[tuple[list[str], tuple[int, int]]], flags: Mapping[str, bool]
    ) -> list[dict[str, Any]]:
        """
        This method sends queries one after another and returns their observations.

        Catalog metadata in the answers is kept in memory.

        Args:
            jobs (list[tuple[list[str], tuple[int, int]]]): The series and the
                first and last year of each query.
            flags (Mapping[str, bool]): The optional fields of the query.

        Returns:
            list[dict[str, Any]]: From :func:`_observation_rows`.

        Raises:
            QuotaExhausted: If the daily quota runs out; the message says how
                many queries were sent.
        """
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
        return rows

    def _pandas(self, series: object, options: Mapping[str, Any]) -> pd.DataFrame:
        """
        This method fetches observations as a pandas frame, for the writers and updates.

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
        This method fetches the observations of one or more series.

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
            annual_average (bool): Add BLS's annual figures (period ``M13``,
                ``Q05`` or ``S03``, frequency ``annual_average``). They are
                averages for prices, rates and job openings, but totals of the
                year for flows such as hires, separations and new work
                stoppages; BLS does not say which. Needs a key.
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
        This method returns the latest observation of each series.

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
        This method returns the catalog metadata of series (title, survey, area, ...).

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
        This method lists the BLS surveys, or describes one.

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
        This method fetches observations and writes them to a file.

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
        This method fetches observations and writes them to a CSV file.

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
        This method fetches observations and writes them to an Excel workbook.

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
        This method fetches observations and writes them to a Parquet file.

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
        This method fetches observations and writes them to a JSON file (one record per row).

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
        This method returns the key and compared columns of an extract.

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
        This method fetches only the observations missing from an already-extracted set.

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

    @staticmethod
    def _starts(
        path: Path, held: _Held, ids: list[str], lookback_years: int
    ) -> dict[str, int]:
        """
        This method returns the year an update re-fetches each series from.

        Args:
            path (Path): The CSV to update, for the log.
            held (_Held): What it holds.
            ids (list[str]): The series asked for.
            lookback_years (int): Years re-fetched, the last stored one
                included.

        Returns:
            dict[str, int]: The start of the look-back for a series the CSV
            holds, but not before its first year; that first year for the
            others.
        """
        first = held.first.year
        back = max(first, held.last.year - max(1, int(lookback_years)) + 1)
        added = [sid for sid in ids if sid not in held.series]
        if added:
            _log.info(
                "%s holds no rows of %s yet: fetching from %d",
                path,
                ", ".join(added),
                first,
            )
        return {sid: back if sid in held.series else first for sid in ids}

    def _warn_absent(
        self, path: Path, held: _Held, fresh: pd.DataFrame, options: Mapping[str, Any]
    ) -> None:
        """
        This method warns of series that neither a CSV nor BLS's answer has rows of.

        Every update asks for them from the CSV's first year, which can use up
        a small daily quota without a result.

        Args:
            path (Path): The CSV to update.
            held (_Held): What it holds.
            fresh (pd.DataFrame): The rows fetched.
            options (Mapping[str, Any]): The :meth:`get_data` arguments they
                were fetched with, ``starts`` included.
        """
        known = held.series.union(fresh["series_id"])
        absent = [sid for sid in options["starts"] if sid not in known]
        if not absent:
            return
        years = _span(held.first.year, options.get("end"))
        _log.warning(
            "BLS has no data for %s from %d to %d, and %s holds none: every run "
            "asks for these years again, in up to %d of the %s queries of a day. "
            "Leave it out of the series.",
            ", ".join(absent),
            *years,
            path,
            len(_queries({years: absent}, self.max_series, self.max_years)),
            self.limit.per_day,
        )

    def _annual_history(
        self, fresh: pd.DataFrame, held: _Held, options: Mapping[str, Any]
    ) -> pd.DataFrame:
        """
        This method completes the series whose annual figures are new to a CSV.

        When ``annual_average`` is asked for later than the rest, the look-back
        brings the annual figures of its own years only. The years before it
        are fetched once for the series that have such figures.

        Args:
            fresh (pd.DataFrame): The rows of the look-back.
            held (_Held): What the CSV holds.
            options (Mapping[str, Any]): The :meth:`get_data` arguments the
                look-back was fetched with, ``starts`` included.

        Returns:
            pd.DataFrame: ``fresh``, with the earlier years of those series.
        """
        annual = fresh.loc[fresh["frequency"] == "annual_average", "series_id"]
        late = sorted(held.series.intersection(annual) - held.annual)
        first = held.first.year
        if not late or options["starts"][late[0]] == first:
            return fresh
        before = options["starts"][late[0]] - 1
        years = {"starts": None, "start": first, "end": before}
        early = self._pandas(late, {**options, **years})
        if early.empty:
            return fresh
        keys, _ = self._keys(fresh, tidy=bool(options.get("tidy")))
        return pd.concat([fresh, early]).sort_values(keys, ignore_index=True)

    def update_csv(
        self,
        path: str | Path,
        series: object,
        lookback_years: int = 5,
        **kwargs: Any,
    ) -> pd.DataFrame:
        """
        This method incrementally updates a CSV with new and revised observations.

        On the first run the whole extract is written (from ``start``, or the
        last three years). Later runs re-fetch the last ``lookback_years``
        years up to the last stored date of the series that lags most (BLS
        revises seasonally adjusted data for up to five years each year), so
        a five-year look-back is one query per series chunk with or without a
        key. They do not go back before the first year stored. A series the
        file does not hold yet is fetched from that year (on every run, with a
        warning, while BLS has no data for it), and so are annual figures that
        are asked for later than the rest. New rows are appended,
        changed values and footnotes overwrite stale ones, and stored history
        is kept. Use the same options on every run. The update is wrapkit's
        ``update_frame``: rows are sorted by the key (``year`` as a number),
        the file has the same bytes on every run, and a stored file with other
        columns (the other shape, other calculations) raises
        ``wrapkit.incremental.SchemaChangeError``.

        Productivity and cost series need the whole file again
        (``lookback_years=200``) after BLS moves their index to a new base year
        or revises them back to 1947. The rows before the look-back would stay
        on the old base, and BLS's answer does not name the base.

        Args:
            path (str | Path): CSV to create or update in place.
            series (object): Series ids.
            lookback_years (int): Years re-fetched, counting the year of the
                last stored date; a number longer than the file re-fetches
                all of it.
            **kwargs (Any): Further :meth:`get_data` arguments (``start``,
                ``end``, ``tidy``, ``calculations``, ...). An explicit
                ``start`` overrides the look-back, for every series; it may
                lie before the first year stored.

        Returns:
            pd.DataFrame: The rows newly added or revised; empty when the file
            was already up to date.
        """
        path = Path(path)
        ids = _series_ids(series)
        options = dict(kwargs)
        tidy = bool(options.get("tidy"))
        held = _held(path) if options.get("start") is None else None
        if held is not None:
            options["starts"] = self._starts(path, held, ids, lookback_years)
        fresh = self._pandas(ids, options)
        if held is not None:
            self._warn_absent(path, held, fresh, options)
            if options.get("annual_average"):
                fresh = self._annual_history(fresh, held, options)
        if fresh.empty:
            # Nothing to add; an empty answer may lack the columns, so it is
            # not handed to the update's column check.
            if read_existing(path, fresh).empty:
                _log.info("No data fetched; %s not written", path)
            else:
                _log.info("%s is already up to date", path)
            return fresh
        keys, values = self._keys(fresh, tidy=tidy)
        result = update_frame(
            path,
            fresh,
            keys,
            [*_TIDY_DIMS, "date"] if tidy else keys,
            value_cols=values,
            number_cols=values[:-1],
            text_cols=["period"],
            numeric_cols=["year"],
        )
        if result.created:
            _log.info("Created %s with %d rows", path, result.rows)
        elif not result.written:
            _log.info("%s is already up to date", path)
        else:
            _log.info(
                "Upserted %d new/revised rows into %s (%d rows total)",
                len(result.changes),
                path,
                result.rows,
            )
        return result.changes
