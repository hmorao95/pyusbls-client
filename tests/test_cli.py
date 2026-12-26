"""This module tests :mod:`pybls.cli`: the Fire commands and the entry point."""

from __future__ import annotations  # For postponed evaluation of annotations

import sys  # For the command-line arguments and streams
from pathlib import Path  # For the temporary output paths
from typing import TYPE_CHECKING, Any  # For type hints

import fire  # For driving the CLI facade
import pandas as pd  # For reading back a CSV
import pytest  # For fixtures, monkeypatching and raises

from pybls import (
    arguments,  # For fixing the current year
    parsing,  # For the columns of an extract
)
from pybls import cli as cli_module  # For the CLI facade and entry points
from pybls import client as client_module  # For the API base URL
from tests.fakes import (
    _client,  # For a client on a fake session
    _echo,  # For an answer that echoes the request
    _FakeSession,  # For the fake session
    _fixture,  # For loading the fixtures
    _ok,  # For a successful answer
    _Resp,  # For canned responses
)

if TYPE_CHECKING:
    pass


# Command line
# --------------------------------------------------------------------------- #
@pytest.fixture
def cli_session(monkeypatch: pytest.MonkeyPatch) -> _FakeSession:
    """This function makes the CLI build a client on a fake session."""
    session = _FakeSession(
        _echo,
        routes={
            f"{client_module.BASE_URL}surveys": _Resp(200, _fixture("surveys.json"))
        },
    )
    monkeypatch.setattr(cli_module, "BLS", lambda: _client(session))
    return session


def test_cli_commands(cli_session: _FakeSession, tmp_path: Path) -> None:
    """This function checks that each subcommand returns text, or writes a file with --out."""
    text = fire.Fire(
        cli_module._Cli, command=["data", "A1,B2", "--start", "2020", "--end", "2020"]
    )
    assert "A1" in text
    assert "B2" in text
    assert cli_session.bodies[-1]["seriesid"] == ["A1", "B2"]
    out = tmp_path / "latest.csv"
    status = fire.Fire(cli_module._Cli, command=["latest", "A1", "--out", str(out)])
    assert status.startswith("Wrote 1 rows")
    assert "Consumer Price Index" in fire.Fire(cli_module._Cli, command=["surveys"])
    target = tmp_path / "up.csv"
    status = fire.Fire(
        cli_module._Cli,
        command=["update_csv", str(target), "A1", "--start", "2019", "--tidy"],
    )
    assert status.startswith("Wrote")
    assert cli_session.bodies[-1]["startyear"] == "2019"
    again = fire.Fire(
        cli_module._Cli,
        command=["update_csv", str(target), "A1", "--start", "2019", "--tidy"],
    )
    assert again.startswith("Wrote 0 new/revised rows")


def test_cli_update_csv_same_command_twice(
    cli_session: _FakeSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """This function checks that a command run again adds nothing, and an added series gets the whole span."""
    monkeypatch.setattr(arguments, "_this_year", lambda: 2024)
    target = tmp_path / "up.csv"
    command = ["update-csv", str(target), "A1", "--start", "2023"]
    fire.Fire(cli_module._Cli, command=command)
    assert fire.Fire(cli_module._Cli, command=command).startswith("Wrote 0 new")
    old = tmp_path / "old.csv"
    fire.Fire(
        cli_module._Cli, command=["update-csv", str(old), "A1", "--start", "2001"]
    )
    fire.Fire(cli_module._Cli, command=["update-csv", str(old), "A1,B2"])
    stored = pd.read_csv(old)
    assert stored.groupby("series_id")["year"].min().to_dict() == {
        "A1": 2001,
        "B2": 2001,
    }


@pytest.mark.parametrize("tidy", [False, True])
def test_cli_prints_values_in_full(cli_session: _FakeSession, *, tidy: bool) -> None:
    """This function checks that a large value beside small ones is printed with all its digits."""
    values = {"A1": "157300476", "B2": "337.196", "C3": "-0.05", "D4": "-"}

    def answer(body: dict[str, Any]) -> _Resp:
        row = {"year": "2026", "period": "M06", "periodName": "June"}
        return _Resp(
            200,
            _ok(
                [
                    {"seriesID": s, "data": [{**row, "value": values[s]}]}
                    for s in body["seriesid"]
                ]
            ),
        )

    cli_session.responder = answer
    command = ["data", "A1,B2,C3,D4", "--start", "2026", "--end", "2026"]
    text = fire.Fire(cli_module._Cli, command=[*command, *["--tidy"] * tidy])
    for value in ("157300476.0", "337.196", "-0.05", "NaN"):
        assert value in text.split()


@pytest.mark.parametrize("header", ["", ",".join(parsing._DATA_COLUMNS) + "\n"])
def test_cli_update_csv_start_on_a_file_without_rows(
    header: str,
    cli_session: _FakeSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """This function checks that --start counts while the file holds no rows, then no longer."""
    monkeypatch.setattr(arguments, "_this_year", lambda: 2024)
    target = tmp_path / "up.csv"
    target.write_text(header, "utf-8")
    command = ["update-csv", str(target), "A1", "--start"]
    fire.Fire(cli_module._Cli, command=[*command, "2001"])
    assert pd.read_csv(target)["year"].min() == 2001
    cli_session.bodies.clear()
    fire.Fire(cli_module._Cli, command=[*command, "1990"])
    assert cli_session.bodies[0]["startyear"] == "2020"


def test_cli_catalog_needs_key(cli_session: _FakeSession) -> None:
    """This function checks that the catalog command without a key fails with a clear message."""
    with pytest.raises(ValueError, match="registration key"):
        fire.Fire(cli_module._Cli, command=["catalog", "A1"])


def test_main_error_exits_1(
    cli_session: _FakeSession,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """This function checks that an expected error prints a short message and exits with code 1."""
    monkeypatch.setattr(sys, "argv", ["pyusbls-client", "data", "A1", "--calculations"])
    with pytest.raises(SystemExit) as info:
        cli_module.main()
    assert info.value.code == 1
    assert "Error: calculations needs a registration key" in capsys.readouterr().err


def test_main_tidy_flag(
    cli_session: _FakeSession,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """This function checks that --tidy is a boolean flag, accepted before other arguments."""
    monkeypatch.setattr(
        sys,
        "argv",
        ["pyusbls-client", "data", "A1", "--tidy", "--start", "2020", "--end", "2020"],
    )
    cli_module.main()
    assert "frequency" in capsys.readouterr().out


# --------------------------------------------------------------------------- #


def test_cli_entry_point_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    """This function checks that ``cli()`` sets UTF-8 pipes, runs ``main()`` and returns None (exit 0)."""
    calls: list[str] = []
    monkeypatch.setattr(cli_module, "_utf8_pipes", lambda: calls.append("pipes"))
    monkeypatch.setattr(cli_module, "main", lambda: calls.append("main"))
    assert cli_module.cli() is None  # type: ignore[func-returns-value]
    assert calls == ["pipes", "main"]


def test_utf8_pipes(monkeypatch: pytest.MonkeyPatch) -> None:
    """This function checks that redirected streams are switched to UTF-8; a console is left alone."""

    class Stream:
        """This class is a stand-in for a text stream."""

        def __init__(self, *, tty: bool) -> None:
            self.tty = tty
            self.encoding = "cp1252"

        def isatty(self) -> bool:
            return self.tty

        def reconfigure(self, encoding: str) -> None:
            self.encoding = encoding

    piped, console = Stream(tty=False), Stream(tty=True)
    monkeypatch.setattr("pybls.cli.io.TextIOWrapper", Stream)
    monkeypatch.setattr(sys, "__stdout__", piped)
    monkeypatch.setattr(sys, "__stderr__", console)
    cli_module._utf8_pipes()
    assert piped.encoding == "utf-8"
    assert console.encoding == "cp1252"
