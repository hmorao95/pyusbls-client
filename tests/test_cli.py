"""Tests for :mod:`pybls.cli`: the Fire commands and the entry point."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING

import fire
import pytest

from pybls import cli as cli_module
from pybls import client as client_module
from tests.fakes import _client, _echo, _FakeSession, _fixture, _Resp

if TYPE_CHECKING:
    pass


# Command line
# --------------------------------------------------------------------------- #
@pytest.fixture
def cli_session(monkeypatch: pytest.MonkeyPatch) -> _FakeSession:
    """Make the CLI build a client on a fake session."""
    session = _FakeSession(
        _echo,
        routes={
            f"{client_module.BASE_URL}surveys": _Resp(200, _fixture("surveys.json"))
        },
    )
    monkeypatch.setattr(cli_module, "BLS", lambda: _client(session))
    return session


def test_cli_commands(cli_session: _FakeSession, tmp_path: Path) -> None:
    """Each subcommand returns text, or writes a file with --out."""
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


def test_cli_catalog_needs_key(cli_session: _FakeSession) -> None:
    """The catalog command without a key fails with a clear message."""
    with pytest.raises(ValueError, match="registration key"):
        fire.Fire(cli_module._Cli, command=["catalog", "A1"])


def test_main_error_exits_1(
    cli_session: _FakeSession,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An expected error prints a short message and exits with code 1."""
    monkeypatch.setattr(sys, "argv", ["pybls-client", "data", "A1", "--calculations"])
    with pytest.raises(SystemExit) as info:
        cli_module.main()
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
    cli_module.main()
    assert "frequency" in capsys.readouterr().out


# --------------------------------------------------------------------------- #


def test_cli_entry_point_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    """``cli()`` sets UTF-8 pipes, runs ``main()`` and returns None (exit 0)."""
    calls: list[str] = []
    monkeypatch.setattr(cli_module, "_utf8_pipes", lambda: calls.append("pipes"))
    monkeypatch.setattr(cli_module, "main", lambda: calls.append("main"))
    assert cli_module.cli() is None  # type: ignore[func-returns-value]
    assert calls == ["pipes", "main"]


def test_utf8_pipes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Redirected streams are switched to UTF-8; a console is left alone."""

    class Stream:
        """A stand-in for a text stream."""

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
