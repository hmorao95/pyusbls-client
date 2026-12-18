"""This module provides fakes shared by the tests: canned BLS answers and a fake session."""

from __future__ import annotations  # For postponed evaluation of annotations

import json  # For reading and serving the fixtures
from pathlib import Path  # For the fixture directory
from typing import TYPE_CHECKING, Any, cast  # For type hints and casts

import requests  # For the session type in casts

from pybls import BLS  # For the client the fakes build
from pybls import client as client_module  # For the API's data URL

if TYPE_CHECKING:
    from collections.abc import Callable  # For the answer function type


FIXTURES = Path(__file__).parent / "fixtures"
KEY = "synthetic-test-key-0123456789"


def _fixture(name: str) -> dict[str, Any]:
    """This function reads a fixture answer."""
    payload: dict[str, Any] = json.loads((FIXTURES / name).read_text("utf-8"))
    return payload


def _ok(series: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """This function returns a successful answer holding ``series``."""
    return {
        "status": "REQUEST_SUCCEEDED",
        "message": [],
        "Results": {"series": series or []},
    }


def _series(sid: str, *years: int) -> dict[str, Any]:
    """This function returns a monthly series with January and February of each year (value = year)."""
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
    """This class is a minimal stand-in for :class:`requests.Response`."""

    def __init__(
        self,
        status: int,
        payload: object,
        headers: dict[str, str] | None = None,
    ) -> None:
        """This method stores the status, body and headers."""
        self.status_code = status
        self.payload = payload
        self.headers = headers or {}
        self.text = payload if isinstance(payload, str) else json.dumps(payload)

    def json(self) -> Any:
        """This method decodes the body."""
        if isinstance(self.payload, str):
            return json.loads(self.payload)
        return self.payload


Reply = _Resp | Exception


class _FakeSession:
    """This class answers POSTs from a responder or a queue, GETs from routes; records calls."""

    def __init__(
        self,
        responder: Callable[[dict[str, Any]], Reply] | None = None,
        queue: list[Reply] | None = None,
        routes: dict[str, Reply] | None = None,
    ) -> None:
        """This method keeps the answers."""
        self.responder = responder
        self.queue = list(queue or [])
        self.routes = routes or {}
        self.bodies: list[dict[str, Any]] = []
        self.gets: list[str] = []
        self.headers: dict[str, str] = {}
        # The headers each POST was sent with.
        self.sent_headers: list[dict[str, str]] = []

    def request(
        self,
        method: str,
        url: str,
        *,
        json: dict[str, Any],
        timeout: float,
        headers: dict[str, str] | None = None,
    ) -> _Resp:
        """This method answers a POST to the data endpoint (BaseClient sends it this way)."""
        assert method == "POST"
        assert url == client_module.DATA_URL
        assert timeout > 0
        self.bodies.append(json)
        self.sent_headers.append(dict(headers or {}))
        if self.queue:
            reply = self.queue.pop(0)
        else:
            assert self.responder is not None
            reply = self.responder(json)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def get(self, url: str, **_kwargs: Any) -> _Resp:
        """This method answers a GET from the routes."""
        self.gets.append(url)
        reply = self.routes[url]
        if isinstance(reply, Exception):
            raise reply
        return reply


def _echo(body: dict[str, Any]) -> _Resp:
    """This function answers every asked series with January and February of every asked year."""
    years = range(int(body["startyear"]), int(body["endyear"]) + 1)
    return _Resp(200, _ok([_series(s, *years) for s in body["seriesid"]]))


def _client(session: _FakeSession, *, key: str | None = None, **kwargs: Any) -> BLS:
    """This function returns a client on a fake session."""
    return BLS(api_key=key, session=cast("requests.Session", session), **kwargs)
