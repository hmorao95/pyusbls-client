# pyusbls-client
*This project is independent and not affiliated with or endorsed by the U.S. Bureau of Labor Statistics (BLS).*
*It was built to make research data extraction from the U.S. Bureau of Labor Statistics (BLS) less burdensome and more reproducible: every request is rate-limited and logged.*

[![CI](https://github.com/hmorao95/pyusbls-client/actions/workflows/ci.yml/badge.svg)](https://github.com/hmorao95/pyusbls-client/actions/workflows/ci.yml)
[![Docs](https://github.com/hmorao95/pyusbls-client/actions/workflows/docs.yml/badge.svg)](https://github.com/hmorao95/pyusbls-client/actions/workflows/docs.yml)
[![PyPI](https://img.shields.io/pypi/v/pyusbls-client.svg)](https://pypi.org/project/pyusbls-client/)
[![GitHub release](https://img.shields.io/github/v/release/hmorao95/pyusbls-client)](https://github.com/hmorao95/pyusbls-client/releases)
[![Downloads](https://static.pepy.tech/badge/pyusbls-client/month)](https://pepy.tech/projects/pyusbls-client)
[![Python](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/downloads/)
[![uv](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/uv/main/assets/badge/v0.json)](https://github.com/astral-sh/uv)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![Checked with mypy](https://img.shields.io/badge/mypy-checked-2a6db2.svg)](https://mypy-lang.org/)
[![zizmor](https://img.shields.io/badge/%F0%9F%8C%88-zizmor-white?labelColor=white)](https://zizmor.sh/)
[![Keep a Changelog](https://img.shields.io/badge/changelog-Keep%20a%20Changelog-orange.svg)](https://keepachangelog.com)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](https://opensource.org/license/mit)

A small, typed Python wrapper for the U.S. Bureau of Labor Statistics (BLS)
[Public Data API](https://www.bls.gov/developers/): consumer prices,
employment and unemployment, wages, producer prices, productivity and the
other BLS time series.

The API caps every query (25 series and 10 years without a key, 50 and 20
with one), allows 25 queries a day without a key and 500 with one, answers
refused queries with HTTP 200 and a status field, and labels periods with its
own codes (`M01`, `M13`, `Q05`, ...). This wrapper handles that for you:

- Fetches any number of series over any span of years, splitting the request
  into queries under the caps; each query counts against the daily quota,
  which the client tracks and enforces before sending.
- Returns one row per observation with a `date` parsed from the period code
  (annual figures kept apart), the value as a number (`-`, "not published",
  as missing) and the footnotes kept (`P: preliminary`, `R: revised`, ...).
- With a key: net and percent changes over 1, 3, 6 and 12 months, annual
  figures and catalog metadata (series title, survey, seasonality, ...).
- Gives the latest observation of each series, and lists the BLS surveys.
- Writes CSV, Excel, Parquet or JSON, and keeps a CSV current with new and
  revised rows (`update_csv`; productivity and cost series need the
  [whole file again](#files-and-incremental-updates) after a new base year).
- Returns the tidy long shape shared with its sibling wrappers, and polars
  frames on request. Throttles requests, retries server errors, never
  retries a quota error, and keeps no copy of answers on disk.

## Quickstart

Install it from PyPI (Python 3.12 or newer). A key is optional.

```bash
pip install pyusbls-client      # or: uv add pyusbls-client
```

For polars output, install the `polars` extra:

```bash
pip install "pyusbls-client[polars]"      # or: uv add "pyusbls-client[polars]"
```

The import name is `pybls` and the command is `pyusbls-client`.

To work on the code instead, you need [git](https://git-scm.com/downloads) and
[uv](https://docs.astral.sh/uv/):

```bash
git clone https://github.com/hmorao95/pyusbls-client.git
cd pyusbls-client
uv sync
```

In a uv project, run it with `uv run` (with pip, drop that prefix):

```bash
# CPI-U (all items, not seasonally adjusted) and the unemployment rate, 2015-today
uv run pyusbls-client data CUUR0000SA0,LNS14000000 --start 2015 --out cpi_unrate.csv

# The latest observation of each
uv run pyusbls-client latest CUUR0000SA0,LNS14000000
```

A bare output filename is written into an `outputs/` folder in the current
directory. Pass a path with a directory to write elsewhere.

### Registration key

Without a key the client uses the keyless limits. A free key raises them
twentyfold and unlocks calculations, annual figures and catalog data.
Register at <https://data.bls.gov/registrationEngine/> (an email address and a
CAPTCHA; the key must be renewed once a year) and put it in the environment:

```bash
export BLS_API_KEY=...        # PowerShell: $env:BLS_API_KEY = "..."
```

The key is read from `BLS_API_KEY` (or passed as `BLS(api_key=...)`). It is
sent in the POST body only, never logged and never shown in `repr`.

## Usage from Python

```python
from pybls import BLS

bls = BLS()  # reads BLS_API_KEY, if set

# Observations: one row per series and period
cpi = bls.get_data(["CUUR0000SA0", "CUSR0000SA0"], start=2000, end=2025)

# Ids may also be one string; start/end take years, "2015-06" or dates
jobs = bls.get_data("CES0000000001,LNS14000000", start="2015")

# Tidy long shape (date, series_id, frequency, value, unit, footnotes)
tidy = bls.get_data("LNS14000000", start=2020, tidy=True)

# polars (needs the polars extra)
pl_frame = bls.get_data("LNS14000000", start=2020, as_polars=True)

# The latest observation of each series
bls.latest(["CUUR0000SA0", "LNS14000000"])

# With a key: changes, annual figures (averages or totals, see below), catalog metadata
keyed = BLS(api_key="...")  # or BLS_API_KEY
keyed.get_data("CUUR0000SA0", start=2020, calculations=True, annual_average=True)
keyed.catalog("CUUR0000SA0")

# The BLS surveys (each call is one query)
bls.surveys()
bls.surveys("CU")
```

`get_data()` returns one row per observation:

| column | meaning |
|---|---|
| `date` | first day of the period (annual figures: 1 January) |
| `series_id` | the BLS series id |
| `frequency` | `monthly`, `quarterly`, `semiannual`, `annual` or `annual_average` (not always an average, see below) |
| `year`, `period`, `period_name` | as BLS gives them (`2025`, `M10`, `October`) |
| `value` | the value; missing where BLS writes `-` (not published) |
| `footnotes` | `code: text` pairs joined by `"; "`, such as `P: preliminary` |
| `net_change_1` ... `pct_change_12` | with `calculations=True` (key) |

Period codes: `M01`-`M12` are months, `Q01`-`Q04` quarters, `S01`-`S02`
halves and `A01` the year; `M13`, `Q05` and `S03` are annual figures. A code
BLS adds later keeps its row with a missing `date` and `frequency`.

**An `annual_average` is not always an average.** BLS calls `M13`, `Q05` and
`S03` only "Annual" and does not say how the figure is made. It is the average
of the months for prices, rates and job openings, but the total of the year for
flows: hires and separations in the job openings survey
(`JTU000000000000000HIL`, `JTU000000000000000TSL`) or the work stoppages that
began in the year (`WSU100`). For the work stoppages in effect (`WSU200`) it is
neither. This package gives all of them the frequency `annual_average`; the
value is the one BLS publishes. Compare it with the months before you use it as
an average.

Without `start` and `end` the last three years are fetched (the API's own
default). A series BLS does not know adds no rows; BLS's message ("Series
does not exist ...") is logged as a warning. Calculations, annual figures and
catalog data need a key, by BLS's documentation: without one the client raises
`ValueError`. From a keyless answer BLS leaves out the calculations and the
catalog data. In December 2026 it still sent the annual figures to a keyless
query that asked for them; the client follows the documentation and does not
ask.

`tidy=True` gives the long shape the sibling wrappers share: `date`,
`series_id`, `frequency`, `value` and `unit`, plus `footnotes` (BLS's terms
ask that its content not be modified, and a preliminary flag matters). The
data API reports no unit, so `unit` is missing; `catalog()` describes each
series.

### Files and incremental updates

```python
bls.to_csv("cpi.csv", "CUUR0000SA0", start=2000)  # also to_excel, to_parquet, to_json

# Create on the first run, then add new rows and revisions
bls.update_csv("labour.csv", "LNS14000000,CES0000000001", start=2000)
bls.update_csv("labour.csv", "LNS14000000,CES0000000001")  # later runs

# Just the new and revised rows, against a frame or a CSV
bls.new_observations("labour.csv", "LNS14000000,CES0000000001", start=2024)
```

Later runs of `update_csv` re-fetch the last five years (`lookback_years`)
up to the last stored date of the series that lags most, because BLS revises
seasonally adjusted data for several years back each year. That is one query
per 25 series without a key (50 with one). Rows are matched on series, year
and period (in the tidy shape on series, frequency and date); a changed value
or footnote counts as a revision. The update is wrapkit's `update_frame`: the
file is sorted by that key and has the same bytes on every run. Use the same
options on every run: a stored file with other columns (the other shape, other
calculations) raises `wrapkit.incremental.SchemaChangeError` instead of mixing
rows.

- **A series added later.** A series the file does not hold yet is fetched from
  the first year stored in the file, which can take more queries on that run.
  Annual figures (`annual_average=True`) asked for later than the rest are
  completed in the same way.
- **A series that BLS has no data for.** It is asked for from the first year on
  every run, because the file cannot show that it was asked for before. In a file
  that starts in 1913 that takes 12 of the 25 queries a day without a key. A
  warning names the series and the number of queries; leave the series out.
- **Earlier years.** The look-back stops at the first year stored in the file.
  Pass an earlier `start` once, from Python, for more. The command line uses
  `--start` only while the file is missing or holds no rows.
- **The whole file again.** `lookback_years=200` (`--lookback-years 200`)
  re-fetches every year from the first one stored. If that needs more queries
  than a day allows, do it for some of the series at a time.
- **Productivity and cost series.** Five years are not enough for series such as
  `PRS85006093` (output per hour). Every few years BLS moves their index to a new
  base year (the last one was 2017=100, since December 2023), and it also revises
  them back to 1947 at times. A later run then leaves the older rows on the old
  base, with a jump where the two meet. BLS's answer does not name the base, so
  the client cannot notice. To check a file, fetch its first years with
  `get_data` and compare: other values for the same quarters mean another base
  or a revision. Re-fetch the whole file then, and after each such release.

## Downloads and memory

Nothing is stored on disk except what you write: every call goes to the API,
so asking for the same series twice sends the queries twice. One client keeps
the catalog metadata of the series it has seen in memory. The only file the
client keeps is the daily-quota ledger (request times only, no data; see
below).

For a replication package, wrapkit can record the answers in a folder and give
them back later without a request. Set `WRAPKIT_SNAPSHOT_DIR` to the folder and
`WRAPKIT_SNAPSHOT` to `record`, then to `replay`. A replay needs no key, also
when the snapshot was recorded with one. The code must ask for the same years
again, so give `end`: without it `get_data()` asks for years up to the current
one, as `latest()` and `catalog()` always do.

## Request limits

The [BLS API FAQ](https://www.bls.gov/developers/api_faqs.htm) (read 5
December 2026) states:

| | without a key (v1 limits) | with a key (v2) |
|---|---|---|
| queries a day | 25 | 500 |
| series per query | 25 | 50 |
| years per query | 10 | 20 |
| rate | 50 requests per 10 seconds | 50 requests per 10 seconds |

The client enforces them as `pybls.RATE_LIMIT` (no key) and
`pybls.RATE_LIMIT_KEYED` (key): **one request every 0.2 s** and **25 or 500
queries in any 24 hours**, and splits every request under the series and
year caps (`pybls.MAX_SERIES`, `MAX_SERIES_KEYED`, `MAX_YEARS`,
`MAX_YEARS_KEYED`). One query is one chunk: 100 series over 30 years is
4 x 3 = 12 queries without a key and 2 x 2 = 4 with one.

Every request, retries included, waits on one throttle shared by every
client in the process. To go slower:

```python
BLS(requests_per_second=1)  # one request a second
```

`None` (the default) or `0` means the limit's rate; a faster rate raises
`wrapkit.http.RateLimitError`.

The daily quota is counted over a rolling 24 hours in a ledger on disk
(`~/.cache/wrapkit/rate_limits/api.bls.gov.json` without a key,
`api.bls.gov-keyed.json` with one), so it survives restarts. The two quotas
are kept apart: BLS counts keyless queries per address and keyed ones per
key. When the quota is used up, `wrapkit.http.QuotaExhausted` (also
`pybls.QuotaExhausted`) is raised before the query is sent; the message says
how many queries of the call were sent. A call that needs more queries than are
left, or than a day allows (60 series from 1939 need 27 without a key), raises it
before the first one, because the answers of an unfinished call are lost.
Queries that leave the 24 hours while the call runs (5 seconds a query are
assumed) are not held against it, so a job may run at the same hour every day.
Processes running at the same time do not lock the ledger, so they can
undercount. Other users of the same address (or key) also count at BLS but not
in this ledger.

BLS's own refusals are not retried: HTTP 429 ("too many requests") and the
HTTP 200 answer whose message says the daily threshold has been reached both
raise `QuotaExhausted` at once (BLS may block users who exceed or circumvent
its limits). Server errors (500, 502, 503, 504) and dropped connections are
retried with backoff; a numeric `Retry-After` on a 503 is waited out in full
up to 120 s. Keyless and keyed clients keep separate request histories, so a
process using both can send up to two requests per 0.2 s.

## Command line

```bash
uv run pyusbls-client data CUUR0000SA0,LNS14000000 --start 2015
uv run pyusbls-client data CUUR0000SA0 --start 2000 --end 2025 --tidy --out cpi.parquet
uv run pyusbls-client data CUUR0000SA0 --start 2020 --calculations --annual-average   # key
uv run pyusbls-client latest CUUR0000SA0,LNS14000000
uv run pyusbls-client catalog CUUR0000SA0                                           # key
uv run pyusbls-client surveys
uv run pyusbls-client update-csv labour.csv LNS14000000,CES0000000001 --start 2000
```

Several series ids are separated by `,`. `--out` picks the format from the
suffix (`.csv`, `.xlsx`, `.parquet`, `.json`). The key is read from
`BLS_API_KEY`, never from a flag. An expected error (bad series id or year, a
keyed option without a key, quota used up, BLS error, HTTP failure) prints
`Error: ...` and exits with code 1.

## Logging

As a library the package only emits records on the `pybls` logger. The CLI
shows warnings (including BLS's messages) on stderr; raise the detail or keep
a full log:

```bash
uv run pyusbls-client --log-level INFO data CUUR0000SA0
uv run pyusbls-client --log-file run.log data CUUR0000SA0 --start 2000
```

## Layout

<!-- docs-layout-start -->

The package follows the [layout shared by every wrapkit-based
wrapper](https://github.com/hmorao95/wrapkit#wrapper-layout): `client.py` is
the only module that makes HTTP requests and `cli.py` holds the command line
and its entry point `pybls.cli:cli`.

```text
src/pybls/
  __init__.py          Public package interface for `pybls`.
  __main__.py          Run the command-line interface as `python -m pybls`.
  arguments.py         Checking and splitting the arguments of a query: series
                       ids and years (no HTTP).
  cli.py               Command-line interface: the `pyusbls-client` console
                       script and `python -m pybls`.
  client.py            Client for the U.S. Bureau of Labor Statistics (BLS)
                       Public Data API.
  exceptions.py        Exceptions raised by `pybls`.
  incremental.py       Incremental CSV updates: the series and dates a CSV
                       holds (no HTTP).
  parsing.py           Reading BLS answers: period codes, footnotes,
                       observations and the frames (no HTTP).
tests/
  __init__.py          Tests for pybls (never the network, but for the
                       live-marked test).
  conftest.py          Shared pytest fixtures.
  fakes.py             Fakes shared by the tests: canned BLS answers and a fake
                       session.
  test_arguments.py    Tests for `pybls.arguments`: years and series ids.
  test_cli.py          Tests for `pybls.cli`: the Fire commands and the entry
                       point.
  test_client.py       Tests for `pybls.client`, on recorded and synthetic BLS
                       answers.
  test_exceptions.py   Tests for `pybls.exceptions`.
  test_incremental.py  Tests for `pybls.incremental`.
  test_init.py         Tests for `pybls` itself: the exports and the versions.
  test_live.py         One live smoke test against the BLS API.
  test_main.py         Tests for `pybls.__main__` (`python -m pybls`).
  test_parsing.py      Tests for `pybls.parsing`: period codes and footnotes.
  fixtures/            Recorded or synthetic answers; NOTICE.md gives their
                       source.
docs/                  Sphinx site.
```

<!-- docs-layout-end -->

## Development

```bash
uv sync
uv run pytest               # tests on recorded and synthetic answers + coverage
uv run pytest -m live       # one smoke test against the real API (one query)
```

Full quality gate (mirrors CI):

```bash
uv run ruff check . && uv run ruff format --check .
uv run codespell src tests docs README.md CHANGELOG.md
uv run deptry src
uv run interrogate -c pyproject.toml src tests   # docstring coverage >= 95%
uv run mypy
uv run ty check
uv run pytest
uv run --group docs sphinx-build -W --keep-going -b html docs docs/_build/html
```

pyusbls-client requires Python 3.12 or newer. In a clone, `uv sync` uses Python 3.12,
set in `.python-version` (uv downloads it if needed). CI runs the checks on
3.12 and the tests on 3.12 and 3.13.

## Documentation

A Sphinx documentation site lives under `docs/`: installation, a usage guide,
the package layout, the API reference generated from the docstrings and the
changelog. CI builds it on every push and pull request
([Docs workflow](https://github.com/hmorao95/pyusbls-client/actions/workflows/docs.yml),
warnings are errors) and publishes it to
<https://hmorao95.github.io/pyusbls-client/> from `main`. To build it locally:

```bash
uv sync --group docs
uv run sphinx-build -W --keep-going -b html docs docs/_build/html
```

## Citation

If you use this wrapper, please cite it (see `CITATION.cff` in the source distribution):

> Morão, H. (2026). *pyusbls-client* (v0.1.0) [Software].
> https://github.com/hmorao95/pyusbls-client

Please also cite the data: U.S. Bureau of Labor Statistics, with the series
ids and the date you retrieved them; see "Data and terms".

## Data and terms

The MIT License covers this code only, not the data.

Data: U.S. Bureau of Labor Statistics (BLS), through the
[BLS Public Data API](https://www.bls.gov/developers/).

- BLS's [copyright information](https://www.bls.gov/opub/copyright-information.htm)
  (read 5 December 2026): BLS material "is in the public domain";
  please cite BLS as the source. The BLS emblem and
  logo may not be used.
- The API's [terms of service](https://www.bls.gov/developers/termsOfService.htm)
  (last modified 30 August 2023, read 5 December 2026) ask users to cite the
  date the data were retrieved, and to state: "BLS.gov cannot vouch for the
  data or analyses derived from these data after the data have been retrieved
  from BLS.gov." Content must not be modified, and BLS.gov must still be cited
  as the source. BLS may block users who exceed or circumvent its limits.

A credit line could read: *Source: U.S. Bureau of Labor Statistics, series
CUUR0000SA0, retrieved 5 December 2026 from the BLS Public Data API. BLS.gov
cannot vouch for the data or analyses derived from these data after the data
have been retrieved from BLS.gov.*

The test fixtures include two answers recorded from the API (public domain)
and synthetic answers (see `tests/fixtures/NOTICE.md`).

This is an independent project, not affiliated with or endorsed by the U.S.
Bureau of Labor Statistics.
