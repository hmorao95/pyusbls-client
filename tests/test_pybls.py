"""
Tests for :mod:`pybls`, on recorded and synthetic BLS answers.

No test calls the network: a fake session answers from ``tests/fixtures``
(see its ``NOTICE.md``). The one live smoke test is marked ``live`` and runs
only with ``pytest -m live``.
"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import fire
import pandas as pd
import pytest
import requests
from wrapkit.http import QuotaExhausted, RateLimitError

import pybls
from pybls import core
from pybls.core import BLS, BLSError

if TYPE_CHECKING:
    from collections.abc import Callable

FIXTURES = Path(__file__).parent / "fixtures"
KEY = "synthetic-test-key-0123456789"


def _fixture(name: str) -> dict[str, Any]:
    """Read a fixture answer."""
    payload: dict[str, Any] = json.loads((FIXTURES / name).read_text("utf-8"))
    return payload


def _ok(series: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """A successful answer holding ``series``."""
    return {
        "status": "REQUEST_SUCCEEDED",
        "message": [],
        "Results": {"series": series or []},
    }


def _series(sid: str, *years: int) -> dict[str, Any]:
    """A monthly series with January and February of each year (value = year)."""
    data = [
        {
            "year": str(year),
            "period": period,
            "periodName": period,
            "value": str(year + n),
            "footnotes": [{}],
        }
        for year in years
        for n, period in enumerate(("M01", "M02"))
    ]
    return {"seriesID": sid, "data": data}


class _Resp:
    """A minimal stand-in for :class:`requests.Response`."""

    def __init__(
        self,
        status: int,
        payload: object,
        headers: dict[str, str] | None = None,
    ) -> None:
        """Store the status, body and headers."""
        self.status_code = status
        self.payload = payload
        self.headers = headers or {}
        self.text = payload if isinstance(payload, str) else json.dumps(payload)

    def json(self) -> Any:
        """Decode the body."""
        if isinstance(self.payload, str):
            return json.loads(self.payload)
        return self.payload


Reply = _Resp | Exception


class _FakeSession:
    """Answers POSTs from a responder or a queue, GETs from routes; records calls."""

    def __init__(
        self,
        responder: Callable[[dict[str, Any]], Reply] | None = None,
        queue: list[Reply] | None = None,
        routes: dict[str, Reply] | None = None,
    ) -> None:
        """Keep the answers."""
        self.responder = responder
        self.queue = list(queue or [])
        self.routes = routes or {}
        self.bodies: list[dict[str, Any]] = []
        self.gets: list[str] = []
        self.headers: dict[str, str] = {}

    def post(self, url: str, *, json: dict[str, Any], timeout: float) -> _Resp:
        """Answer a POST to the data endpoint."""
        assert url == core.DATA_URL
        self.bodies.append(json)
        if self.queue:
            reply = self.queue.pop(0)
        else:
            assert self.responder is not None
            reply = self.responder(json)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def get(self, url: str, **_kwargs: Any) -> _Resp:
        """Answer a GET from the routes."""
        self.gets.append(url)
        reply = self.routes[url]
        if isinstance(reply, Exception):
            raise reply
        return reply


def _echo(body: dict[str, Any]) -> _Resp:
    """Answer every asked series with January and February of every asked year."""
    years = range(int(body["startyear"]), int(body["endyear"]) + 1)
    return _Resp(200, _ok([_series(s, *years) for s in body["seriesid"]]))


def _client(session: _FakeSession, *, key: str | None = None, **kwargs: Any) -> BLS:
    """A client on a fake session."""
    return BLS(api_key=key, session=cast("requests.Session", session), **kwargs)


# --------------------------------------------------------------------------- #
# Package surface
# --------------------------------------------------------------------------- #
def test_exports() -> None:
    """The package re-exports the public names."""
    assert pybls.BLS is BLS
    assert pybls.QuotaExhausted is QuotaExhausted
    assert set(pybls.__all__) == set(core.__all__)


def test_version_matches_citation() -> None:
    """The version in pyproject.toml, CITATION.cff and the README agree."""
    root = Path(__file__).parents[1]
    pyproject = (root / "pyproject.toml").read_text("utf-8")
    citation = (root / "CITATION.cff").read_text("utf-8")
    readme = (root / "README.md").read_text("utf-8")
    version = pyproject.split('version = "', 1)[1].split('"', 1)[0]
    assert f'version: "{version}"' in citation
    assert f"(v{version})" in readme


def test_repr_hides_key_and_no_disk_state() -> None:
    """The repr says whether there is a key, never the key; no cache."""
    client = BLS(api_key=KEY)
    assert repr(client) == "BLS(keyed=True, timeout=60.0)"
    assert KEY not in repr(client)
    assert repr(BLS()) == "BLS(keyed=False, timeout=60.0)"
    assert not hasattr(client, "cache_dir")


def test_key_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """BLS_API_KEY is read when no key is passed; blanks mean no key."""
    monkeypatch.setenv("BLS_API_KEY", f"  {KEY} ")
    assert BLS().api_key == KEY
    monkeypatch.setenv("BLS_API_KEY", "  ")
    assert BLS().api_key is None


def test_new_session_gets_user_agent() -> None:
    """A session the client makes names the package."""
    assert "pybls-client" in str(BLS().session.headers["User-Agent"])


# --------------------------------------------------------------------------- #
# Limits
# --------------------------------------------------------------------------- #
def test_rate_limit_constants() -> None:
    """The limits are the FAQ's, with their source."""
    for limit in (core.RATE_LIMIT, core.RATE_LIMIT_KEYED):
        assert limit.interval == pytest.approx(0.2)  # 50 requests per 10 s
        assert "api_faqs.htm" in limit.source
        assert "2026-12-05" in limit.source
    assert core.RATE_LIMIT.per_day == 25
    assert core.RATE_LIMIT_KEYED.per_day == 500
    assert (core.MAX_SERIES, core.MAX_SERIES_KEYED) == (25, 50)
    assert (core.MAX_YEARS, core.MAX_YEARS_KEYED) == (10, 20)


def test_keyed_and_keyless_limits() -> None:
    """A key switches the caps and the quota; the two quotas are kept apart."""
    keyless, keyed = BLS(), BLS(api_key=KEY)
    assert (keyless.max_series, keyless.max_years) == (25, 10)
    assert (keyed.max_series, keyed.max_years) == (50, 20)
    assert keyless.limit is core.RATE_LIMIT
    assert keyed.limit is core.RATE_LIMIT_KEYED
    assert keyless._throttle._ledger is not keyed._throttle._ledger
    assert keyless._throttle._ledger is not None
    assert keyless._throttle._ledger.limit == 25
    assert keyed._throttle._ledger is not None
    assert keyed._throttle._ledger.limit == 500
    assert keyless._throttle._state is BLS()._throttle._state


@pytest.mark.parametrize("rate", [None, 0, 5.0])
def test_default_rate_is_the_limit(rate: float | None) -> None:
    """None, 0 and 5 all mean the limit's rate."""
    assert BLS(requests_per_second=rate)._throttle.interval == pytest.approx(0.2)


def test_faster_rate_raises_and_slower_allowed() -> None:
    """A faster rate is refused; a slower one is kept."""
    with pytest.raises(RateLimitError, match="exceeds the provider's limit"):
        BLS(requests_per_second=10.0)
    assert BLS(requests_per_second=1.0)._throttle.interval == pytest.approx(1.0)


def test_every_request_waits(sleeps: list[float]) -> None:
    """Each query after the first waits for its turn."""
    session = _FakeSession(_echo)
    client = _client(session)
    client.get_data("A1", 2020, 2020)
    client.get_data("A1", 2020, 2020)  # asked again: a query, and a wait
    assert len(session.bodies) == 2
    assert len(sleeps) == 1
    assert 0.1 < sleeps[0] <= 0.2


def test_quota_counted_before_sending() -> None:
    """The 26th keyless query in 24 hours is refused before it is sent."""
    session = _FakeSession(_echo)
    client = _client(session)
    for _ in range(25):
        client.get_data("A1", 2020, 2020)
    with pytest.raises(QuotaExhausted, match="0 of 1 queries"):
        client.get_data("A1", 2020, 2020)
    assert len(session.bodies) == 25
    # The keyed quota is a separate ledger, still free.
    keyed = _client(session, key=KEY)
    keyed.get_data("A1", 2020, 2020)
    assert len(session.bodies) == 26


# --------------------------------------------------------------------------- #
# Fetching
# --------------------------------------------------------------------------- #
def test_get_data_recorded_answer() -> None:
    """A recorded keyless answer parses into the documented columns."""
    session = _FakeSession(queue=[_Resp(200, _fixture("data_keyless.json"))])
    client = _client(session)
    frame = client.get_data(
        "CUUR0000SA0 LNS14000000;CES0000000001X,prs85006092,APU000074714",
        2025,
        2026,
    )
    assert session.bodies == [
        {
            "seriesid": [
                "CUUR0000SA0",
                "LNS14000000",
                "CES0000000001X",
                "PRS85006092",
                "APU000074714",
            ],
            "startyear": "2025",
            "endyear": "2026",
        }
    ]
    assert list(frame.columns) == core._DATA_COLUMNS
    assert "CES0000000001X" not in set(frame["series_id"])
    cpi = frame[frame["series_id"] == "CUUR0000SA0"]
    assert len(cpi) == 23  # 2025 with its annual average, 2026 to October
    oct25 = cpi[(cpi["year"] == 2025) & (cpi["period"] == "M10")].iloc[0]
    assert pd.isna(oct25["value"])  # not published: BLS writes "-"
    assert str(oct25["footnotes"]).startswith(
        "X: Data unavailable due to the 2025 lapse"
    )
    m13 = cpi[cpi["period"] == "M13"].iloc[0]
    assert (m13["frequency"], m13["date"]) == (
        "annual_average",
        pd.Timestamp("2025-01-01"),
    )
    assert m13["value"] == pytest.approx(321.943)
    oct26 = cpi[(cpi["year"] == 2026) & (cpi["period"] == "M10")].iloc[0]
    assert oct26["date"] == pd.Timestamp("2026-10-01")
    assert oct26["value"] == pytest.approx(337.511)
    assert oct26["frequency"] == "monthly"
    prod = frame[frame["series_id"] == "PRS85006092"]
    assert set(prod["frequency"]) == {"quarterly", "annual_average"}  # Q05
    q2 = prod[(prod["year"] == 2026) & (prod["period"] == "Q02")].iloc[0]
    assert q2["date"] == pd.Timestamp("2026-04-01")
    assert q2["footnotes"] == "R: revised"
    assert frame["year"].dtype == "Int64"
    assert frame["value"].dtype == "float64"
    assert frame["series_id"].is_monotonic_increasing


def test_messages_are_logged(caplog: pytest.LogCaptureFixture) -> None:
    """BLS's messages (an unknown series, disabled options) become warnings."""
    session = _FakeSession(queue=[_Resp(200, _fixture("data_keyless.json"))])
    with caplog.at_level(logging.WARNING, logger="pybls"):
        _client(session).get_data("CUUR0000SA0", 2025, 2026)
    assert "Series does not exist for Series CES0000000001X" in caplog.text


def test_keyed_answer_with_options() -> None:
    """Annual averages, calculations, catalog and odd periods parse."""
    session = _FakeSession(queue=[_Resp(200, _fixture("data_keyed.json"))])
    client = _client(session, key=KEY)
    frame = client.get_data(
        ["XXSYN0000001", "XXSYN0000002"],
        "2024-01",
        "2025",
        calculations=True,
        annual_average=True,
        catalog=True,
    )
    body = session.bodies[0]
    assert body["registrationkey"] == KEY
    assert body["catalog"] is body["calculations"] is body["annualaverage"] is True
    calcs = [
        "net_change_1",
        "net_change_3",
        "net_change_6",
        "net_change_12",
        "pct_change_1",
        "pct_change_3",
        "pct_change_6",
        "pct_change_12",
    ]
    assert list(frame.columns) == [*core._DATA_COLUMNS, *calcs]
    one = frame[frame["series_id"] == "XXSYN0000001"].set_index("period")
    assert one.loc["M13", "frequency"] == "annual_average"
    assert one.loc["M13", "date"] == pd.Timestamp("2025-01-01")
    assert one.loc["M02", "pct_change_12"] == pytest.approx(4.1)
    assert one.loc["M02", "footnotes"] == "P: preliminary"
    assert pd.isna(one.loc["M13", "net_change_1"])
    two = frame[frame["series_id"] == "XXSYN0000002"].set_index("period")
    assert one.index.tolist() == ["M01", "M02", "M13"]
    assert two.loc["S02", "date"] == pd.Timestamp("2025-07-01")
    assert pd.isna(two.loc["S02", "value"])  # "-" is a missing value
    assert two.loc["S02", "footnotes"] == "U: not available; X"
    assert two.loc["S03", "frequency"] == "annual_average"
    assert two.loc["A01", "frequency"] == "annual"
    assert two.loc["A01", "date"] == pd.Timestamp("2024-01-01")
    assert pd.isna(two.loc["W05", "date"])  # unknown codes keep their row
    assert pd.isna(two.loc["W05", "frequency"])
    assert client._catalog["XXSYN0000001"]["survey_abbreviation"] == "XX"


def test_tidy_shape() -> None:
    """The tidy shape is the shared one, plus the footnotes."""
    session = _FakeSession(queue=[_Resp(200, _fixture("data_keyed.json"))])
    tidy = _client(session, key=KEY).get_data(
        "XXSYN0000001,XXSYN0000002", 2024, 2025, annual_average=True, tidy=True
    )
    assert list(tidy.columns) == [
        "date",
        "series_id",
        "frequency",
        "value",
        "unit",
        "footnotes",
    ]
    assert tidy["unit"].isna().all()
    rows = tidy[tidy["series_id"] == "XXSYN0000001"]
    assert rows["frequency"].tolist() == ["annual_average", "monthly", "monthly"]
    feb = rows[rows["date"] == pd.Timestamp("2025-02-01")].iloc[0]
    assert feb["footnotes"] == "P: preliminary"
    assert feb["value"] == pytest.approx(102.0)
    s02 = tidy[tidy["date"] == pd.Timestamp("2025-07-01")].iloc[0]
    assert s02["footnotes"] == "U: not available; X"


def test_empty_answer() -> None:
    """No data gives an empty frame in either shape."""
    session = _FakeSession(lambda _body: _Resp(200, _ok()))
    client = _client(session)
    frame = client.get_data("A1", 2020, 2020)
    assert frame.empty
    assert list(frame.columns) == core._DATA_COLUMNS
    tidy = client.get_data("A1", 2020, 2020, tidy=True)
    assert tidy.empty
    assert "footnotes" in tidy.columns


def test_polars_output() -> None:
    """as_polars returns a polars frame."""
    session = _FakeSession(_echo)
    frame = _client(session).get_data("A1", 2020, 2020, as_polars=True)
    assert type(frame).__module__.startswith("polars")
    assert frame.height == 2


def test_chunks_series_and_years_keyless() -> None:
    """60 series over 25 years without a key: 3 x 3 queries."""
    session = _FakeSession(_echo)
    ids = [f"S{i:03d}" for i in range(60)]
    frame = _client(session).get_data(ids, 2000, 2024)
    assert len(session.bodies) == 9
    assert [len(b["seriesid"]) for b in session.bodies[::3]] == [25, 25, 10]
    assert [(b["startyear"], b["endyear"]) for b in session.bodies[:3]] == [
        ("2000", "2009"),
        ("2010", "2019"),
        ("2020", "2024"),
    ]
    assert len(frame) == 60 * 25 * 2
    assert not frame.duplicated(["series_id", "year", "period"]).any()


def test_chunks_keyed() -> None:
    """With a key, 60 series over 25 years are 2 x 2 queries."""
    session = _FakeSession(_echo)
    _client(session, key=KEY).get_data([f"S{i:03d}" for i in range(60)], 2000, 2024)
    assert len(session.bodies) == 4
    assert [len(b["seriesid"]) for b in session.bodies] == [50, 50, 10, 10]
    assert {(b["startyear"], b["endyear"]) for b in session.bodies} == {
        ("2000", "2019"),
        ("2020", "2024"),
    }


def test_default_span(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without start and end the last three years are asked for."""
    monkeypatch.setattr(core, "_this_year", lambda: 2026)
    session = _FakeSession(_echo)
    _client(session).get_data("A1")
    assert (session.bodies[0]["startyear"], session.bodies[0]["endyear"]) == (
        "2024",
        "2026",
    )


def test_this_year() -> None:
    """The current year is a plausible int."""
    assert core._this_year() >= 2026


@pytest.mark.parametrize(
    ("value", "year"),
    [
        (2020, 2020),
        ("2020", 2020),
        ("2020-06", 2020),
        (pd.Timestamp("2019-05-01"), 2019),
    ],
)
def test_year(value: object, year: int) -> None:
    """Years are read from ints, text and dates."""
    assert core._year(value) == year


def test_bad_arguments() -> None:
    """Bad years, spans and ids are refused before any request."""
    session = _FakeSession(_echo)
    client = _client(session)
    with pytest.raises(ValueError, match="Not a year"):
        client.get_data("A1", "last year")
    with pytest.raises(ValueError, match="after end"):
        client.get_data("A1", 2021, 2020)
    with pytest.raises(ValueError, match="No series id"):
        client.get_data(" , ")
    with pytest.raises(ValueError, match="Not a BLS series id"):
        client.get_data("CUUR0000SA0,BAD.ID")
    assert core._series_ids(123) == ["123"]
    assert session.bodies == []


@pytest.mark.parametrize("option", ["calculations", "annual_average", "catalog"])
def test_keyed_options_need_a_key(option: str) -> None:
    """Keyed-only options raise without a key, before any request."""
    session = _FakeSession(_echo)
    client: Any = _client(session)
    with pytest.raises(ValueError, match="needs a registration key"):
        client.get_data("A1", 2020, 2020, **{option: True})
    assert session.bodies == []


# --------------------------------------------------------------------------- #
# Errors and retries
# --------------------------------------------------------------------------- #
def test_quota_message_in_200() -> None:
    """A 200 with the daily-threshold message raises QuotaExhausted, unretried."""
    session = _FakeSession(queue=[_Resp(200, _fixture("quota_exceeded.json"))])
    with pytest.raises(QuotaExhausted, match="daily threshold") as info:
        _client(session).get_data("A1", 2020, 2020)
    assert "BLS_API_KEY" in str(info.value)
    assert "0 of 1 queries" in str(info.value)
    assert len(session.bodies) == 1


def test_invalid_key_message() -> None:
    """An invalid key says keys are renewed yearly, and never shows the key."""
    session = _FakeSession(queue=[_Resp(200, _fixture("invalid_key.json"))])
    with pytest.raises(BLSError, match="renewed once a year") as info:
        _client(session, key=KEY).get_data("A1", 2020, 2020)
    assert KEY not in str(info.value)


def test_other_refusal() -> None:
    """Any other refused query is a BLSError with BLS's message."""
    failed = {"status": "REQUEST_FAILED", "message": ["Invalid parameters."]}
    session = _FakeSession(queue=[_Resp(200, failed)])
    with pytest.raises(BLSError, match=r"REQUEST_FAILED.*Invalid parameters"):
        _client(session).get_data("A1", 2020, 2020)


def test_unexpected_answers() -> None:
    """A non-dict JSON answer or a body that is not JSON is a BLSError."""
    session = _FakeSession(queue=[_Resp(200, [1, 2]), _Resp(200, "<html>oops")])
    client = _client(session)
    with pytest.raises(BLSError, match="unexpected answer"):
        client.get_data("A1", 2020, 2020)
    with pytest.raises(BLSError, match="not JSON"):
        client.get_data("A1", 2020, 2020)


def test_http_429_not_retried() -> None:
    """A 429 is the quota (or burst) limit: raised at once, never retried."""
    session = _FakeSession(
        queue=[_Resp(429, "Too Many Requests", {"Retry-After": "5"})]
    )
    with pytest.raises(QuotaExhausted, match="HTTP 429"):
        _client(session).get_data("A1", 2020, 2020)
    assert len(session.bodies) == 1


def test_http_error() -> None:
    """A 4xx is a BLSError quoting the status."""
    session = _FakeSession(queue=[_Resp(400, "Bad Request")])
    with pytest.raises(BLSError, match="HTTP 400"):
        _client(session).get_data("A1", 2020, 2020)


def test_5xx_retried_with_retry_after(sleeps: list[float]) -> None:
    """A 503 waits its Retry-After, then the query is sent again."""
    session = _FakeSession(
        _echo, queue=[_Resp(503, "busy", {"Retry-After": "7"}), _Resp(502, "bad")]
    )
    frame = _client(session).get_data("A1", 2020, 2020)
    assert len(session.bodies) == 3
    assert len(frame) == 2
    assert sleeps[0] == pytest.approx(7.0)


def test_5xx_gives_up() -> None:
    """After the retries a 5xx is a BLSError."""
    session = _FakeSession(queue=[_Resp(500, "down")] * 2)
    with pytest.raises(BLSError, match="HTTP 500"):
        _client(session, max_retries=1).get_data("A1", 2020, 2020)
    assert len(session.bodies) == 2


def test_transport_errors() -> None:
    """Dropped connections are retried; certificate errors and others are not."""
    session = _FakeSession(_echo, queue=[requests.ConnectionError("reset")])
    assert len(_client(session).get_data("A1", 2020, 2020)) == 2
    assert len(session.bodies) == 2
    ssl = _FakeSession(_echo, queue=[requests.exceptions.SSLError("cert")])
    with pytest.raises(requests.exceptions.SSLError):
        _client(ssl).get_data("A1", 2020, 2020)
    assert len(ssl.bodies) == 1
    always = _FakeSession(lambda _b: requests.Timeout("slow"))
    with pytest.raises(requests.Timeout):
        _client(always, max_retries=1).get_data("A1", 2020, 2020)
    assert len(always.bodies) == 2


def test_key_never_logged(caplog: pytest.LogCaptureFixture) -> None:
    """Debug logs and messages do not show the key."""
    session = _FakeSession(_echo)
    with caplog.at_level(logging.DEBUG):
        _client(session, key=KEY).get_data("A1", 2020, 2020)
        logging.getLogger("pybls").warning("echo %s", KEY)
    assert KEY not in caplog.text


# --------------------------------------------------------------------------- #
# Latest, catalog, surveys
# --------------------------------------------------------------------------- #
def test_latest_uses_the_flag() -> None:
    """The row BLS flags as latest is kept, one per series."""
    session = _FakeSession(queue=[_Resp(200, _fixture("data_keyless.json"))])
    frame = _client(session).latest("CUUR0000SA0,LNS14000000,PRS85006092")
    assert frame["series_id"].tolist() == [
        "APU000074714",
        "CUUR0000SA0",
        "LNS14000000",
        "PRS85006092",
    ]
    unrate = frame.set_index("series_id").loc["LNS14000000"]
    assert (unrate["year"], unrate["period"]) == (2026, "M11")
    assert "_latest" not in frame.columns


def test_latest_falls_back_to_last_date() -> None:
    """Without the flag, the last non-average observation is taken."""
    session = _FakeSession(_echo)
    frame = _client(session).latest("A1", tidy=True)
    assert len(frame) == 1
    assert frame["date"].iloc[0].month == 2


def test_catalog_from_memory_and_fetched() -> None:
    """Catalog rows come from memory when seen, else from one query."""
    session = _FakeSession(queue=[_Resp(200, _fixture("data_keyed.json"))])
    client = _client(session, key=KEY)
    frame = client.catalog("XXSYN0000001,XXSYN0000002")
    assert len(session.bodies) == 1
    body = session.bodies[0]
    assert body["catalog"] is True
    assert body["startyear"] == body["endyear"]
    assert frame.columns[0] == "series_id"
    assert str(frame.loc[0, "series_title"]).startswith("Synthetic monthly")
    assert pd.isna(frame.loc[1, "series_title"])  # BLS has no catalog for it
    again = client.catalog("XXSYN0000001")
    assert len(session.bodies) == 1  # answered from memory
    assert again.loc[0, "survey_name"] == "Synthetic Survey"


def test_catalog_needs_a_key() -> None:
    """Without a key the catalog is refused."""
    with pytest.raises(ValueError, match="needs a registration key"):
        BLS().catalog("A1")


def test_surveys() -> None:
    """The survey list parses; one survey too."""
    one = {
        "status": "REQUEST_SUCCEEDED",
        "message": [],
        "Results": {
            "survey": [{"survey_abbreviation": "CU", "survey_name": "CPI-Urban"}]
        },
    }
    session = _FakeSession(
        routes={
            f"{core.BASE_URL}surveys": _Resp(200, _fixture("surveys.json")),
            f"{core.BASE_URL}surveys/CU": _Resp(200, one),
            f"{core.BASE_URL}surveys/ZZ": _Resp(200, _ok()),
        }
    )
    client = _client(session)
    frame = client.surveys()
    assert len(frame) == 71
    assert frame.loc[0, "survey_abbreviation"] == "AP"
    assert client.surveys("cu").loc[0, "survey_name"] == "CPI-Urban"
    empty = client.surveys("zz")
    assert empty.empty
    assert list(empty.columns) == ["survey_abbreviation", "survey_name"]


def test_surveys_single_dict_and_429() -> None:
    """A single survey given as an object parses; a 429 is the quota."""
    single = {
        "status": "REQUEST_SUCCEEDED",
        "Results": {"survey": {"survey_abbreviation": "LN", "survey_name": "CPS"}},
    }
    session = _FakeSession(
        routes={
            f"{core.BASE_URL}surveys/LN": _Resp(200, single),
            f"{core.BASE_URL}surveys": _Resp(429, "Too Many Requests"),
        }
    )
    client = _client(session, max_retries=0)
    assert client.surveys("LN").loc[0, "survey_name"] == "CPS"
    with pytest.raises(QuotaExhausted):
        client.surveys()


# --------------------------------------------------------------------------- #
# Export and incremental updates
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("method", "suffix"),
    [
        ("to_csv", "csv"),
        ("to_excel", "xlsx"),
        ("to_parquet", "parquet"),
        ("to_json", "json"),
    ],
)
def test_exports_write_files(method: str, suffix: str, tmp_path: Path) -> None:
    """Each writer fetches and writes one file."""
    client = _client(_FakeSession(_echo))
    path = getattr(client, method)(
        tmp_path / f"out.{suffix}", "A1,B2", start=2020, end=2020
    )
    assert path.exists()
    assert path.stat().st_size > 0


def test_update_csv_first_run_then_upsert(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first run writes all; later runs re-fetch the look-back and upsert."""
    monkeypatch.setattr(core, "_this_year", lambda: 2024)
    path = tmp_path / "bls.csv"
    session = _FakeSession(_echo)
    client = _client(session)
    first = client.update_csv(path, "A1,B2", start=2015)
    assert len(first) == 2 * 10 * 2
    assert (session.bodies[0]["startyear"], session.bodies[0]["endyear"]) == (
        "2015",
        "2024",
    )

    # Nothing changed: the file is left alone.
    assert client.update_csv(path, "A1,B2").empty
    assert session.bodies[1]["startyear"] == "2020"  # five years up to 2024

    # A new year and a revised value.
    monkeypatch.setattr(core, "_this_year", lambda: 2025)

    def revised(body: dict[str, Any]) -> _Resp:
        answer = _echo(body).json()
        answer["Results"]["series"][0]["data"][0]["value"] = "9999"  # A1, January 2023
        answer["Results"]["series"][0]["data"][0]["footnotes"] = [
            {"code": "P", "text": "preliminary"}
        ]
        return _Resp(200, answer)

    session.responder = revised
    delta = client.update_csv(path, "A1,B2", lookback_years=2)
    assert session.bodies[-1]["startyear"] == "2023"
    stored = pd.read_csv(path, dtype={"year": "Int64"})
    assert len(stored) == 2 * 11 * 2
    assert len(delta) == 2 * 2 + 1  # 2025 for both series, one revision
    first_row = stored[(stored["series_id"] == "A1") & (stored["year"] == 2023)]
    assert first_row["value"].tolist() == [9999.0, 2024.0]
    assert first_row["footnotes"].tolist()[0] == "P: preliminary"
    assert (
        stored.groupby("series_id")["year"]
        .apply(lambda y: y.is_monotonic_increasing)
        .all()
    )


def test_update_csv_tidy(tmp_path: Path) -> None:
    """The tidy shape is keyed by series, frequency and date."""
    path = tmp_path / "tidy.csv"
    session = _FakeSession(_echo)
    client = _client(session)
    client.update_csv(path, "A1", start=2020, end=2021, tidy=True)
    assert client.update_csv(path, "A1", start=2020, end=2021, tidy=True).empty
    session.responder = lambda body: _echo({**body, "endyear": "2022"})
    delta = client.update_csv(path, "A1", start=2020, end=2022, tidy=True)
    assert len(delta) == 2
    stored = pd.read_csv(path)
    assert list(stored.columns) == [
        "date",
        "series_id",
        "frequency",
        "value",
        "unit",
        "footnotes",
    ]
    assert len(stored) == 6


def test_update_csv_empty_fetch_writes_nothing(tmp_path: Path) -> None:
    """An empty first fetch does not create the file."""
    path = tmp_path / "none.csv"
    client = _client(_FakeSession(lambda _b: _Resp(200, _ok())))
    assert client.update_csv(path, "A1", start=2020, end=2020).empty
    assert not path.exists()


def test_update_csv_foreign_file(tmp_path: Path) -> None:
    """A CSV without series_id and date is refused."""
    path = tmp_path / "other.csv"
    path.write_text("a,b\n1,2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="is it a BLS extract"):
        _client(_FakeSession(_echo)).update_csv(path, "A1")
    blank = tmp_path / "blank.csv"
    blank.write_text("series_id,date\n", encoding="utf-8")
    assert core._last_date(blank) is None


def test_new_observations(tmp_path: Path) -> None:
    """Only rows missing from (or revised in) the existing extract return."""
    client = _client(_FakeSession(_echo))
    existing = client.get_data("A1", 2020, 2020)
    new = client.new_observations(existing, "A1", start=2020, end=2021)
    assert sorted(new["year"].unique().tolist()) == [2021]
    changed = existing.copy()
    changed.loc[0, "value"] = -1.0
    assert len(client.new_observations(changed, "A1", start=2020, end=2020)) == 1
    assert client.new_observations(
        changed, "A1", start=2020, end=2020, include_revisions=False
    ).empty
    assert (
        len(
            client.new_observations(
                tmp_path / "missing.csv", "A1", start=2020, end=2020
            )
        )
        == 2
    )


# --------------------------------------------------------------------------- #
# Command line
# --------------------------------------------------------------------------- #
@pytest.fixture
def cli_session(monkeypatch: pytest.MonkeyPatch) -> _FakeSession:
    """Make the CLI build a client on a fake session."""
    session = _FakeSession(
        _echo,
        routes={f"{core.BASE_URL}surveys": _Resp(200, _fixture("surveys.json"))},
    )
    monkeypatch.setattr(core, "BLS", lambda: _client(session))
    return session


def test_cli_commands(cli_session: _FakeSession, tmp_path: Path) -> None:
    """Each subcommand returns text, or writes a file with --out."""
    text = fire.Fire(
        core._Cli, command=["data", "A1,B2", "--start", "2020", "--end", "2020"]
    )
    assert "A1" in text
    assert "B2" in text
    assert cli_session.bodies[-1]["seriesid"] == ["A1", "B2"]
    out = tmp_path / "latest.csv"
    status = fire.Fire(core._Cli, command=["latest", "A1", "--out", str(out)])
    assert status.startswith("Wrote 1 rows")
    assert "Consumer Price Index" in fire.Fire(core._Cli, command=["surveys"])
    target = tmp_path / "up.csv"
    status = fire.Fire(
        core._Cli,
        command=["update_csv", str(target), "A1", "--start", "2019", "--tidy"],
    )
    assert status.startswith("Wrote")
    assert cli_session.bodies[-1]["startyear"] == "2019"
    again = fire.Fire(
        core._Cli,
        command=["update_csv", str(target), "A1", "--start", "2019", "--tidy"],
    )
    assert again.startswith("Wrote 0 new/revised rows")


def test_cli_catalog_needs_key(cli_session: _FakeSession) -> None:
    """The catalog command without a key fails with a clear message."""
    with pytest.raises(ValueError, match="registration key"):
        fire.Fire(core._Cli, command=["catalog", "A1"])


def test_main_error_exits_1(
    cli_session: _FakeSession,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An expected error prints a short message and exits with code 1."""
    monkeypatch.setattr(sys, "argv", ["pybls-client", "data", "A1", "--calculations"])
    with pytest.raises(SystemExit) as info:
        core.main()
    assert info.value.code == 1
    assert "Error: calculations needs a registration key" in capsys.readouterr().err


def test_main_tidy_flag(
    cli_session: _FakeSession,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """--tidy is a boolean flag, accepted before other arguments."""
    monkeypatch.setattr(
        sys,
        "argv",
        ["pybls-client", "data", "A1", "--tidy", "--start", "2020", "--end", "2020"],
    )
    core.main()
    assert "frequency" in capsys.readouterr().out


# --------------------------------------------------------------------------- #
# Live
# --------------------------------------------------------------------------- #
@pytest.mark.live
def test_live_smoke() -> None:
    """The real API answers one small query (one query of the daily quota)."""
    frame = BLS().get_data("CUUR0000SA0,LNS14000000", 2024, 2025)
    assert set(frame["series_id"]) == {"CUUR0000SA0", "LNS14000000"}
    assert set(frame["frequency"]) <= {"monthly", "annual_average"}
    # October 2025 was not published (lapse in appropriations): missing.
    assert frame["value"].dropna().gt(0).all()
    assert frame["date"].min() == pd.Timestamp("2024-01-01")


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("period", "date", "frequency"),
    [
        ("M01", "2020-01-01", "monthly"),
        ("M12", "2020-12-01", "monthly"),
        ("M13", "2020-01-01", "annual_average"),
        ("Q04", "2020-10-01", "quarterly"),
        ("Q05", "2020-01-01", "annual_average"),
        ("S02", "2020-07-01", "semiannual"),
        ("S03", "2020-01-01", "annual_average"),
        ("A01", "2020-01-01", "annual"),
        ("M00", None, None),
        ("A02", None, None),
        ("W01", None, None),
    ],
)
def test_period_date(period: str, date: str | None, frequency: str | None) -> None:
    """Period codes map to the period's first day and frequency."""
    stamp, freq = core._period_date(2020, period)
    assert stamp == (None if date is None else pd.Timestamp(date))
    assert freq == frequency


def test_footnotes_odd_shapes(tmp_path: Path) -> None:
    """Footnotes that are not objects are skipped; a missing CSV has no date."""
    assert core._footnotes([{}, "x", {"text": "only text"}]) == "only text"
    assert core._footnotes(None) is None
    assert core._last_date(tmp_path / "missing.csv") is None
