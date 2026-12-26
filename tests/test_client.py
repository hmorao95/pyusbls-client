"""
This module tests :mod:`pybls.client`, on recorded and synthetic BLS answers.

No test calls the network: a fake session answers from ``tests/fixtures``
(see its ``NOTICE.md``).
"""

from __future__ import annotations  # For postponed evaluation of annotations

import logging  # For log levels and the HTTP loggers
import ssl  # For a certificate failure
from pathlib import Path  # For the temporary output paths
from types import SimpleNamespace  # For a throttle without wrapkit's count
from typing import TYPE_CHECKING, Any  # For type hints

import pandas as pd  # For reading back DataFrames and NaN checks
import pytest  # For fixtures, markers and raises
import requests  # For transport errors
from wrapkit.http import QuotaExhausted, RateLimitError  # For the quota and rate errors
from wrapkit.incremental import SchemaChangeError  # For the column-change error
from wrapkit.snapshot import SnapshotMiss  # For a request a snapshot does not hold
from wrapkit.testing import FakeResponse  # For answers a snapshot can store
from wrapkit.testing import FakeSession as WrapkitSession  # For a caller's session

from pybls import (
    BLS,  # For the client
    BLSError,  # For the API error
    arguments,  # For the argument helpers
    incremental,  # For the incremental helpers
    parsing,  # For the parsing helpers
)
from pybls import client as client_module  # For the module's constants and helpers
from tests.fakes import (
    KEY,  # For the fake key
    _client,  # For a client on a fake session
    _echo,  # For an answer that echoes the request
    _FakeSession,  # For the fake session
    _fixture,  # For loading the fixtures
    _ok,  # For a successful answer
    _Resp,  # For canned responses
)

if TYPE_CHECKING:
    pass


def test_repr_hides_key_and_no_disk_state() -> None:
    """This function checks that the repr says whether there is a key, never the key; no cache."""
    client = BLS(api_key=KEY)
    assert repr(client) == "BLS(keyed=True, timeout=60.0)"
    assert KEY not in repr(client)
    assert repr(BLS()) == "BLS(keyed=False, timeout=60.0)"
    assert not hasattr(client, "cache_dir")


def test_key_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """This function checks that BLS_API_KEY is read when no key is passed; blanks mean no key."""
    monkeypatch.setenv("BLS_API_KEY", f"  {KEY} ")
    assert BLS().api_key == KEY
    monkeypatch.setenv("BLS_API_KEY", "  ")
    assert BLS().api_key is None


def test_empty_key_falls_back_to_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """This function checks that an empty ``api_key`` reads BLS_API_KEY too (the ``_resolve_key`` hook)."""
    monkeypatch.setenv("BLS_API_KEY", KEY)
    assert BLS(api_key="").api_key == KEY
    assert BLS(api_key=f" {KEY}2 ").api_key == f"{KEY}2"


def test_new_session_gets_user_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    """This function checks that a session the client makes sends a User-Agent naming the package."""
    client = BLS()
    sent: list[dict[str, Any]] = []

    def request(method: str, url: str, **kwargs: Any) -> _Resp:
        sent.append({"method": method, "url": url, **kwargs})
        return _echo(kwargs["json"])

    monkeypatch.setattr(client.session, "request", request)
    client.get_data("A1", 2020, 2020)
    agent = sent[0]["headers"]["User-Agent"]
    assert "pyusbls-client/" in agent
    assert agent.endswith("+https://github.com/hmorao95/pyusbls-client)")
    assert sent[0]["timeout"] == pytest.approx(60.0)


def test_callers_session_keeps_its_user_agent() -> None:
    """This function checks that a session with its own User-Agent keeps it (force_user_agent is off)."""
    session = _FakeSession(_echo)
    session.headers["User-Agent"] = "custom/1.0"
    _client(session).get_data("A1", 2020, 2020)
    assert "User-Agent" not in session.sent_headers[0]
    stock = _FakeSession(_echo)
    stock.headers["User-Agent"] = "python-requests/2.32.0"
    _client(stock).get_data("A1", 2020, 2020)
    assert "pyusbls-client/" in stock.sent_headers[0]["User-Agent"]


def test_close_keeps_a_callers_session(monkeypatch: pytest.MonkeyPatch) -> None:
    """This function checks that ``with`` closes the client's own session, never one passed in."""
    session = WrapkitSession()
    with BLS(session=session):
        pass
    assert not session.closed
    closed: list[bool] = []
    with BLS() as client:
        monkeypatch.setattr(client.session, "close", lambda: closed.append(True))
    assert closed == [True]


# --------------------------------------------------------------------------- #
# Limits
# --------------------------------------------------------------------------- #
def test_rate_limit_constants() -> None:
    """This function checks that the limits are the FAQ's, with their source."""
    for limit in (client_module.RATE_LIMIT, client_module.RATE_LIMIT_KEYED):
        assert limit.interval == pytest.approx(0.2)  # 50 requests per 10 s
        assert "api_faqs.htm" in limit.source
        assert "2026-12-05" in limit.source
    assert client_module.RATE_LIMIT.per_day == 25
    assert client_module.RATE_LIMIT_KEYED.per_day == 500
    assert (client_module.MAX_SERIES, client_module.MAX_SERIES_KEYED) == (25, 50)
    assert (client_module.MAX_YEARS, client_module.MAX_YEARS_KEYED) == (10, 20)


def test_keyed_and_keyless_limits() -> None:
    """This function checks that a key switches the caps and the quota; the two quotas are kept apart."""
    keyless, keyed = BLS(), BLS(api_key=KEY)
    assert (keyless.max_series, keyless.max_years) == (25, 10)
    assert (keyed.max_series, keyed.max_years) == (50, 20)
    assert keyless.limit is client_module.RATE_LIMIT
    assert keyed.limit is client_module.RATE_LIMIT_KEYED
    assert keyless._throttle._ledger is not keyed._throttle._ledger
    assert keyless._throttle._ledger is not None
    assert keyless._throttle._ledger.limit == 25
    assert keyed._throttle._ledger is not None
    assert keyed._throttle._ledger.limit == 500
    assert keyless._throttle._state is BLS()._throttle._state


@pytest.mark.parametrize("rate", [None, 0, 5.0])
def test_default_rate_is_the_limit(rate: float | None) -> None:
    """This function checks that None, 0 and 5 all mean the limit's rate."""
    assert BLS(requests_per_second=rate)._throttle.interval == pytest.approx(0.2)


def test_faster_rate_raises_and_slower_allowed() -> None:
    """This function checks that a faster rate is refused; a slower one is kept."""
    with pytest.raises(RateLimitError, match="exceeds the provider's limit"):
        BLS(requests_per_second=10.0)
    assert BLS(requests_per_second=1.0)._throttle.interval == pytest.approx(1.0)


def test_every_request_waits(sleeps: list[float]) -> None:
    """This function checks that each query after the first waits for its turn."""
    session = _FakeSession(_echo)
    client = _client(session)
    client.get_data("A1", 2020, 2020)
    client.get_data("A1", 2020, 2020)  # asked again: a query, and a wait
    assert len(session.bodies) == 2
    assert len(sleeps) == 1
    assert 0.1 < sleeps[0] <= 0.2


def test_quota_counted_before_sending() -> None:
    """This function checks that the 26th keyless query in 24 hours is refused before it is sent."""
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


def test_call_over_the_daily_limit_sends_nothing() -> None:
    """This function checks that a call that needs more queries than a day allows is refused unsent."""
    session = _FakeSession(_echo)
    client = _client(session)
    ids = [f"S{i:03d}" for i in range(60)]
    message = r"27 queries are needed and 25 are allowed .*\(0 of 27 queries"
    with pytest.raises(QuotaExhausted, match=message) as info:
        client.get_data(ids, 1939, 2026)
    assert "BLS_API_KEY" in str(info.value)
    assert session.bodies == []
    keyed = _client(session, key=KEY)
    many = [f"S{i:05d}" for i in range(50 * 251)]
    with pytest.raises(QuotaExhausted, match="502 queries are needed") as info:
        keyed.get_data(many, 2000, 2030)
    assert "BLS_API_KEY" not in str(info.value)
    assert session.bodies == []


def test_call_over_the_rest_of_the_day_sends_nothing(tmp_path: Path) -> None:
    """This function checks that a call that needs more queries than are left is refused unsent."""
    session = _FakeSession(_echo)
    client = _client(session)
    client.get_data("A1", 1810, 2026)  # 22 queries
    with pytest.raises(QuotaExhausted, match=r"4 .* and 3 are left .*\(0 of 4"):
        client.get_data("A1", 1990, 2026)
    with pytest.raises(QuotaExhausted, match=r"4 .* and 3 are left"):
        client.latest([f"S{i:03d}" for i in range(80)])
    # The queries of the look-back and of an added series are counted together.
    path = tmp_path / "bls.csv"
    _client(_FakeSession(_echo), key=KEY).update_csv(path, "A1", start=2001)
    written = path.read_bytes()
    with pytest.raises(QuotaExhausted, match=r"4 .* and 3 are left"):
        client.update_csv(path, "A1,B2", end=2026)
    assert path.read_bytes() == written
    assert len(session.bodies) == 22
    client.get_data("A1", 2000, 2026)
    assert len(session.bodies) == 25


def test_same_call_every_day_is_not_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """This function checks that queries that leave the 24 hours while a call runs are not held against it."""
    midnight = 1_800_000_000.0
    now = [midnight]
    monkeypatch.setattr("time.time", lambda: now[0])

    def answer(body: dict[str, Any]) -> _Resp:
        now[0] += 1.0
        return _echo(body)

    session = _FakeSession(answer)
    client = _client(session)
    for day in range(3):
        now[0] = midnight + day * 86400
        client.get_data("A1", 1850, 2026)  # 18 of the 25 queries
    assert len(session.bodies) == 3 * 18
    now[0] = midnight + 3 * 86400 - 3600  # an hour earlier than the day before
    with pytest.raises(QuotaExhausted, match=r"18 .* and 7 are left .* in 1\.0 h"):
        client.get_data("A1", 1850, 2026)
    assert len(session.bodies) == 3 * 18


@pytest.mark.parametrize("ledger", [None, object()])
def test_call_without_wrapkits_count(ledger: object) -> None:
    """This function checks that only the daily limit is compared when wrapkit's private count is missing."""
    session = _FakeSession(_echo)
    client = _client(session)
    throttle: Any = SimpleNamespace(_ledger=ledger, wait=lambda: None)
    client._throttle = throttle
    assert len(client.get_data("A1", 2020, 2024)) == 10
    with pytest.raises(QuotaExhausted, match="27 queries are needed and 25"):
        client.get_data([f"S{i:03d}" for i in range(60)], 1939, 2026)
    assert len(session.bodies) == 1


# --------------------------------------------------------------------------- #
# Fetching
# --------------------------------------------------------------------------- #
def test_get_data_recorded_answer() -> None:
    """This function checks that a recorded keyless answer parses into the documented columns."""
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
    assert list(frame.columns) == parsing._DATA_COLUMNS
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
    """This function checks that BLS's messages (an unknown series, disabled options) become warnings."""
    session = _FakeSession(queue=[_Resp(200, _fixture("data_keyless.json"))])
    with caplog.at_level(logging.WARNING, logger="pybls"):
        _client(session).get_data("CUUR0000SA0", 2025, 2026)
    assert "Series does not exist for Series CES0000000001X" in caplog.text


def test_keyed_answer_with_options() -> None:
    """This function checks that annual averages, calculations, catalog and odd periods parse."""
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
    assert list(frame.columns) == [*parsing._DATA_COLUMNS, *calcs]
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
    """This function checks that the tidy shape is the shared one, plus the footnotes."""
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
    """This function checks that no data gives an empty frame in either shape."""
    session = _FakeSession(lambda _body: _Resp(200, _ok()))
    client = _client(session)
    frame = client.get_data("A1", 2020, 2020)
    assert frame.empty
    assert list(frame.columns) == parsing._DATA_COLUMNS
    tidy = client.get_data("A1", 2020, 2020, tidy=True)
    assert tidy.empty
    assert "footnotes" in tidy.columns


def test_polars_output() -> None:
    """This function checks that as_polars returns a polars frame."""
    session = _FakeSession(_echo)
    frame = _client(session).get_data("A1", 2020, 2020, as_polars=True)
    assert type(frame).__module__.startswith("polars")
    assert frame.height == 2


def test_chunks_series_and_years_keyless() -> None:
    """This function checks that 60 series over 25 years without a key take 3 x 3 queries."""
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
    """This function checks that with a key, 60 series over 25 years are 2 x 2 queries."""
    session = _FakeSession(_echo)
    _client(session, key=KEY).get_data([f"S{i:03d}" for i in range(60)], 2000, 2024)
    assert len(session.bodies) == 4
    assert [len(b["seriesid"]) for b in session.bodies] == [50, 50, 10, 10]
    assert {(b["startyear"], b["endyear"]) for b in session.bodies} == {
        ("2000", "2019"),
        ("2020", "2024"),
    }


def test_default_span(monkeypatch: pytest.MonkeyPatch) -> None:
    """This function checks that without start and end the last three years are asked for."""
    # _span (arguments) and the client both read the current year.
    monkeypatch.setattr(arguments, "_this_year", lambda: 2026)
    monkeypatch.setattr(client_module, "_this_year", lambda: 2026)
    session = _FakeSession(_echo)
    _client(session).get_data("A1")
    assert (session.bodies[0]["startyear"], session.bodies[0]["endyear"]) == (
        "2024",
        "2026",
    )


def test_bad_arguments() -> None:
    """This function checks that bad years, spans and ids are refused before any request."""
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
    assert arguments._series_ids(123) == ["123"]
    assert session.bodies == []


@pytest.mark.parametrize("option", ["calculations", "annual_average", "catalog"])
def test_keyed_options_need_a_key(option: str) -> None:
    """This function checks that keyed-only options raise without a key, before any request."""
    session = _FakeSession(_echo)
    client: Any = _client(session)
    with pytest.raises(ValueError, match="needs a registration key"):
        client.get_data("A1", 2020, 2020, **{option: True})
    assert session.bodies == []


# --------------------------------------------------------------------------- #
# Snapshots
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(("author", "reader"), [(KEY, None), (None, KEY)])
def test_replay_with_or_without_a_key(
    author: str | None,
    reader: str | None,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """This function checks that a snapshot replays whether or not it was recorded with a key."""
    monkeypatch.setenv("WRAPKIT_SNAPSHOT", "record")
    monkeypatch.setenv("WRAPKIT_SNAPSHOT_DIR", str(tmp_path))
    session: Any = _FakeSession()
    session.responder = lambda body: FakeResponse(json=_echo(body).json())
    ids = [f"S{i:03d}" for i in range(30)]
    recorded = BLS(api_key=author, session=session).get_data(ids, 1995, 2024)
    assert len(session.bodies) == (2 if author else 6)

    monkeypatch.setenv("WRAPKIT_SNAPSHOT", "replay")
    client = BLS(api_key=reader, session=WrapkitSession())  # it has no answer to give
    pd.testing.assert_frame_equal(client.get_data(ids, 1995, 2024), recorded)
    with pytest.raises(SnapshotMiss, match="holds no answer"):
        client.get_data(ids, 1990, 2024)
    with pytest.raises(SnapshotMiss, match="holds no answer"):
        client.get_data("S001", 2020, 2024)


def test_replay_of_keyed_options(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """This function checks that options that need a key are replayed without one, and the key is not stored."""
    monkeypatch.setenv("WRAPKIT_SNAPSHOT", "record")
    monkeypatch.setenv("WRAPKIT_SNAPSHOT_DIR", str(tmp_path))
    answer = FakeResponse(json=_fixture("data_keyed.json"))
    author = BLS(api_key=KEY, session=WrapkitSession(answer, answer))
    options: dict[str, Any] = {"calculations": True, "annual_average": True}
    ids = "XXSYN0000001,XXSYN0000002"
    recorded = author.get_data(ids, 2024, 2025, **options)
    catalog = author.catalog(ids)
    stored = [p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()]
    assert stored
    assert not any(KEY.encode() in content for content in stored)

    monkeypatch.setenv("WRAPKIT_SNAPSHOT", "replay")
    client = BLS(session=WrapkitSession())
    pd.testing.assert_frame_equal(client.get_data(ids, 2024, 2025, **options), recorded)
    pd.testing.assert_frame_equal(client.catalog(ids), catalog)


# --------------------------------------------------------------------------- #
# Errors and retries
# --------------------------------------------------------------------------- #
def test_quota_message_in_200() -> None:
    """This function checks that a 200 with the daily-threshold message raises QuotaExhausted, unretried."""
    session = _FakeSession(queue=[_Resp(200, _fixture("quota_exceeded.json"))])
    with pytest.raises(QuotaExhausted, match="daily threshold") as info:
        _client(session).get_data("A1", 2020, 2020)
    assert "BLS_API_KEY" in str(info.value)
    assert "0 of 1 queries" in str(info.value)
    assert len(session.bodies) == 1


def test_invalid_key_message() -> None:
    """This function checks that an invalid key says keys are renewed yearly, and never shows the key."""
    session = _FakeSession(queue=[_Resp(200, _fixture("invalid_key.json"))])
    with pytest.raises(BLSError, match="renewed once a year") as info:
        _client(session, key=KEY).get_data("A1", 2020, 2020)
    assert KEY not in str(info.value)


def test_other_refusal() -> None:
    """This function checks that any other refused query is a BLSError with BLS's message."""
    failed = {"status": "REQUEST_FAILED", "message": ["Invalid parameters."]}
    session = _FakeSession(queue=[_Resp(200, failed)])
    with pytest.raises(BLSError, match=r"REQUEST_FAILED.*Invalid parameters"):
        _client(session).get_data("A1", 2020, 2020)


def test_unexpected_answers() -> None:
    """This function checks that a non-dict JSON answer or a body that is not JSON is a BLSError."""
    session = _FakeSession(queue=[_Resp(200, [1, 2]), _Resp(200, "<html>oops")])
    client = _client(session)
    with pytest.raises(BLSError, match="unexpected answer"):
        client.get_data("A1", 2020, 2020)
    with pytest.raises(BLSError, match="not JSON"):
        client.get_data("A1", 2020, 2020)


def test_http_429_not_retried() -> None:
    """This function checks that a 429 is the quota (or burst) limit: raised at once, never retried."""
    session = _FakeSession(
        queue=[_Resp(429, "Too Many Requests", {"Retry-After": "5"})]
    )
    with pytest.raises(QuotaExhausted, match="HTTP 429"):
        _client(session).get_data("A1", 2020, 2020)
    assert len(session.bodies) == 1


def test_http_error() -> None:
    """This function checks that a 4xx is a BLSError quoting the status."""
    session = _FakeSession(queue=[_Resp(400, "Bad Request")])
    with pytest.raises(BLSError, match="HTTP 400"):
        _client(session).get_data("A1", 2020, 2020)


def test_5xx_retried_with_retry_after(sleeps: list[float]) -> None:
    """This function checks that a 503 waits its Retry-After, then the query is sent again."""
    session = _FakeSession(
        _echo, queue=[_Resp(503, "busy", {"Retry-After": "7"}), _Resp(502, "bad")]
    )
    frame = _client(session).get_data("A1", 2020, 2020)
    assert len(session.bodies) == 3
    assert len(frame) == 2
    assert sleeps[0] == pytest.approx(7.0)


def test_5xx_gives_up() -> None:
    """This function checks that after the retries a 5xx is a BLSError."""
    session = _FakeSession(queue=[_Resp(500, "down")] * 2)
    with pytest.raises(BLSError, match="HTTP 500"):
        _client(session, max_retries=1).get_data("A1", 2020, 2020)
    assert len(session.bodies) == 2


def test_transport_errors() -> None:
    """This function checks that dropped connections are retried; certificate errors and others are not."""
    session = _FakeSession(_echo, queue=[requests.ConnectionError("reset")])
    assert len(_client(session).get_data("A1", 2020, 2020)) == 2
    assert len(session.bodies) == 2
    failed = ssl.SSLCertVerificationError(1, "certificate verify failed")
    cert = _FakeSession(_echo, queue=[requests.exceptions.SSLError(failed)])
    with pytest.raises(requests.exceptions.SSLError):
        _client(cert).get_data("A1", 2020, 2020)
    assert len(cert.bodies) == 1
    # Another SSL error (a handshake cut short) may be transient: retried.
    handshake = _FakeSession(_echo, queue=[requests.exceptions.SSLError("eof")])
    assert len(_client(handshake).get_data("A1", 2020, 2020)) == 2
    assert len(handshake.bodies) == 2
    always = _FakeSession(lambda _b: requests.Timeout("slow"))
    with pytest.raises(requests.Timeout):
        _client(always, max_retries=1).get_data("A1", 2020, 2020)
    assert len(always.bodies) == 2


def test_key_never_logged(caplog: pytest.LogCaptureFixture) -> None:
    """This function checks that debug logs and messages do not show the key."""
    session = _FakeSession(_echo)
    with caplog.at_level(logging.DEBUG):
        _client(session, key=KEY).get_data("A1", 2020, 2020)
        logging.getLogger("pybls").warning("echo %s", KEY)
    assert KEY not in caplog.text


# --------------------------------------------------------------------------- #
# Latest, catalog, surveys
# --------------------------------------------------------------------------- #
def test_latest_uses_the_flag() -> None:
    """This function checks that the row BLS flags as latest is kept, one per series."""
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
    """This function checks that without the flag, the last non-average observation is taken."""
    session = _FakeSession(_echo)
    frame = _client(session).latest("A1", tidy=True)
    assert len(frame) == 1
    assert frame["date"].iloc[0].month == 2


def test_catalog_from_memory_and_fetched() -> None:
    """This function checks that catalog rows come from memory when seen, else from one query."""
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
    """This function checks that without a key the catalog is refused."""
    with pytest.raises(ValueError, match="needs a registration key"):
        BLS().catalog("A1")


def test_surveys() -> None:
    """This function checks that the survey list parses; one survey too."""
    one = {
        "status": "REQUEST_SUCCEEDED",
        "message": [],
        "Results": {
            "survey": [{"survey_abbreviation": "CU", "survey_name": "CPI-Urban"}]
        },
    }
    session = _FakeSession(
        routes={
            f"{client_module.BASE_URL}surveys": _Resp(200, _fixture("surveys.json")),
            f"{client_module.BASE_URL}surveys/CU": _Resp(200, one),
            f"{client_module.BASE_URL}surveys/ZZ": _Resp(200, _ok()),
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
    """This function checks that a single survey given as an object parses; a 429 is the quota."""
    single = {
        "status": "REQUEST_SUCCEEDED",
        "Results": {"survey": {"survey_abbreviation": "LN", "survey_name": "CPS"}},
    }
    session = _FakeSession(
        routes={
            f"{client_module.BASE_URL}surveys/LN": _Resp(200, single),
            f"{client_module.BASE_URL}surveys": _Resp(429, "Too Many Requests"),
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
    """This function checks that each writer fetches and writes one file."""
    client = _client(_FakeSession(_echo))
    path = getattr(client, method)(
        tmp_path / f"out.{suffix}", "A1,B2", start=2020, end=2020
    )
    assert path.exists()
    assert path.stat().st_size > 0


def test_update_csv_first_run_then_upsert(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """This function checks that the first run writes all; later runs re-fetch the look-back and upsert."""
    # _span (arguments) and the client both read the current year.
    monkeypatch.setattr(arguments, "_this_year", lambda: 2024)
    monkeypatch.setattr(client_module, "_this_year", lambda: 2024)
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
    # _span (arguments) and the client both read the current year.
    monkeypatch.setattr(arguments, "_this_year", lambda: 2025)
    monkeypatch.setattr(client_module, "_this_year", lambda: 2025)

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


def _years_sent(session: _FakeSession) -> list[tuple[list[str], str, str]]:
    """This function returns the series, first and last year of every query sent."""
    return [(b["seriesid"], b["startyear"], b["endyear"]) for b in session.bodies]


@pytest.mark.parametrize("tidy", [False, True])
def test_update_csv_added_series(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    *,
    tidy: bool,
) -> None:
    """This function checks that a series new to the file is fetched from the file's first year."""
    monkeypatch.setattr(arguments, "_this_year", lambda: 2024)
    path, whole = tmp_path / "bls.csv", tmp_path / "whole.csv"
    session = _FakeSession(_echo)
    client = _client(session)
    client.update_csv(path, "A1", start=2001, tidy=tidy)
    session.bodies.clear()
    with caplog.at_level(logging.INFO, logger="pybls"):
        added = client.update_csv(path, iter(["B2", "A1", "C3"]), tidy=tidy)
    assert _years_sent(session) == [
        (["B2", "C3"], "2001", "2010"),
        (["B2", "C3"], "2011", "2020"),
        (["B2", "C3"], "2021", "2024"),
        (["A1"], "2020", "2024"),
    ]
    assert "holds no rows of B2, C3 yet: fetching from 2001" in caplog.text
    assert len(added) == 2 * 24 * 2
    client.update_csv(whole, "A1,B2,C3", start=2001, tidy=tidy)
    assert path.read_bytes() == whole.read_bytes()

    # From then on the added series are like the others: one query for all.
    session.bodies.clear()
    assert client.update_csv(path, "B2,A1,C3", tidy=tidy).empty
    assert _years_sent(session) == [(["B2", "A1", "C3"], "2020", "2024")]


@pytest.mark.parametrize("tidy", [False, True])
def test_update_csv_series_without_data(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    *,
    tidy: bool,
) -> None:
    """This function checks that a series BLS has no data for is named in a warning, with its queries."""
    monkeypatch.setattr(arguments, "_this_year", lambda: 2024)
    path = tmp_path / "bls.csv"

    def answer(body: dict[str, Any]) -> _Resp:
        known = [s for s in body["seriesid"] if s != "NONE1"]
        return _echo({**body, "seriesid": known})

    session = _FakeSession(answer)
    client = _client(session)
    client.update_csv(path, "A1", start=1985, tidy=tidy)
    for series, sent in (("A1,NONE1", 5), ("NONE1", 4)):
        session.bodies.clear()
        caplog.clear()
        assert client.update_csv(path, series, tidy=tidy).empty
        assert len(session.bodies) == sent
        assert "no data for NONE1 from 1985 to 2024" in caplog.text
        assert "in up to 4 of the 25 queries of a day" in caplog.text
    caplog.clear()
    client.update_csv(path, "A1", tidy=tidy)
    assert not caplog.records


def _with_annual(body: dict[str, Any]) -> _Resp:
    """This function answers as ``_echo``, with an annual figure for A1 when they are asked for."""
    answer = _echo(body).json()
    for series in answer["Results"]["series"]:
        if series["seriesID"] == "A1" and body.get("annualaverage"):
            series["data"] += [
                {"year": str(y), "period": "M13", "periodName": "Annual", "value": "1"}
                for y in range(int(body["startyear"]), int(body["endyear"]) + 1)
            ]
    return _Resp(200, answer)


@pytest.mark.parametrize("tidy", [False, True])
def test_update_csv_added_annual_figures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, tidy: bool
) -> None:
    """This function checks that annual figures asked for later reach back to the file's first year."""
    monkeypatch.setattr(arguments, "_this_year", lambda: 2024)
    path, whole = tmp_path / "bls.csv", tmp_path / "whole.csv"
    session = _FakeSession(_with_annual)
    client = _client(session, key=KEY)
    client.update_csv(path, "A1,B2", start=2001, tidy=tidy)
    session.bodies.clear()
    added = client.update_csv(path, "A1,B2", annual_average=True, tidy=tidy)
    # B2 has no annual figures, so its history is not read again.
    assert _years_sent(session) == [
        (["A1", "B2"], "2020", "2024"),
        (["A1"], "2001", "2019"),
    ]
    assert added["frequency"].tolist() == ["annual_average"] * 24
    assert added["date"].is_monotonic_increasing
    client.update_csv(whole, "A1,B2", start=2001, annual_average=True, tidy=tidy)
    assert path.read_bytes() == whole.read_bytes()
    session.bodies.clear()
    assert client.update_csv(path, "A1,B2", annual_average=True, tidy=tidy).empty
    assert _years_sent(session) == [(["A1", "B2"], "2020", "2024")]


@pytest.mark.parametrize("start", [None, 2023])
def test_update_csv_adds_nothing_before_the_file(
    start: int | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """This function checks that the look-back stops at the file's first year; ``start`` reaches further."""
    monkeypatch.setattr(arguments, "_this_year", lambda: 2024)
    path = tmp_path / "bls.csv"
    session = _FakeSession(_echo)
    client = _client(session)
    client.update_csv(path, "A1", start=start)
    written = path.read_bytes()
    first = str(start or 2022)
    for lookback in (5, 200):
        assert client.update_csv(path, "A1", lookback_years=lookback).empty
        assert _years_sent(session)[-1] == (["A1"], first, "2024")
    assert path.read_bytes() == written
    assert client.update_csv(path, "A1", start=2020)["year"].min() == 2020


def test_update_csv_completes_an_old_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """This function checks that a series stored with five years only is completed by a long look-back."""
    monkeypatch.setattr(arguments, "_this_year", lambda: 2024)
    path, whole = tmp_path / "bls.csv", tmp_path / "whole.csv"
    client = _client(_FakeSession(_echo))
    client.update_csv(whole, "A1,B2", start=2001)
    client.update_csv(path, "A1", start=2001)
    client.update_csv(path, "B2", start=2020)  # as earlier versions stored it
    client.update_csv(path, "A1,B2")
    assert path.read_bytes() != whole.read_bytes()
    client.update_csv(path, "A1,B2", lookback_years=200)
    assert path.read_bytes() == whole.read_bytes()


def test_update_csv_tidy(tmp_path: Path) -> None:
    """This function checks that the tidy shape is keyed by series, frequency and date."""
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
    """This function checks that an empty fetch does not create the file, nor touch a stored one."""
    path = tmp_path / "none.csv"
    client = _client(_FakeSession(lambda _b: _Resp(200, _ok())))
    assert client.update_csv(path, "A1", start=2020, end=2020).empty
    assert not path.exists()
    stored = tmp_path / "tidy.csv"
    _client(_FakeSession(_echo)).update_csv(stored, "A1", start=2020, tidy=True)
    written = stored.read_bytes()
    assert client.update_csv(stored, "A1", start=2020, end=2020, tidy=True).empty
    assert stored.read_bytes() == written


def test_update_csv_refuses_other_shape(tmp_path: Path) -> None:
    """This function checks that a stored file of the other shape raises and is left as it is."""
    path = tmp_path / "bls.csv"
    client = _client(_FakeSession(_echo))
    client.update_csv(path, "A1", start=2020, end=2021, tidy=True)
    written = path.read_bytes()
    assert b"\r\n" not in written
    with pytest.raises(SchemaChangeError):
        client.update_csv(path, "A1", start=2020, end=2021)
    assert path.read_bytes() == written


def test_update_csv_foreign_file(tmp_path: Path) -> None:
    """This function checks that a CSV without series_id and date is refused."""
    path = tmp_path / "other.csv"
    path.write_text("a,b\n1,2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="is it a BLS extract"):
        _client(_FakeSession(_echo)).update_csv(path, "A1")
    blank = tmp_path / "blank.csv"
    blank.write_text("series_id,date\n", encoding="utf-8")
    assert incremental._last_date(blank) is None


def test_new_observations(tmp_path: Path) -> None:
    """This function checks that only rows missing from (or revised in) the existing extract return."""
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
