# bls-api

[![CI](https://github.com/hmorao95/bls-api/actions/workflows/ci.yml/badge.svg)](https://github.com/hmorao95/bls-api/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![uv](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/uv/main/assets/badge/v0.json)](https://github.com/astral-sh/uv)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![Checked with mypy](https://img.shields.io/badge/mypy-checked-2a6db2.svg)](https://mypy-lang.org/)
[![Keep a Changelog](https://img.shields.io/badge/changelog-Keep%20a%20Changelog-orange.svg)](CHANGELOG.md)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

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
  (annual averages kept apart), the value as a number (`-`, "not published",
  as missing) and the footnotes kept (`P: preliminary`, `R: revised`, ...).
- With a key: net and percent changes over 1, 3, 6 and 12 months, annual
  averages and catalog metadata (series title, survey, seasonality, ...).
- Gives the latest observation of each series, and lists the BLS surveys.
- Writes CSV, Excel, Parquet or JSON, and keeps a CSV current with new and
  revised rows (`update_csv`).
- Returns the tidy long shape shared with its sibling wrappers, and polars
  frames on request. Throttles requests, retries server errors, never
  retries a quota error, and keeps no copy of answers on disk.

## Quickstart

You need [git](https://git-scm.com/downloads) and
[uv](https://docs.astral.sh/uv/). A key is optional.

```bash
git clone https://github.com/hmorao95/bls-api.git
cd bls-api
uv sync

# CPI-U (all items, not seasonally adjusted) and the unemployment rate, 2015-today
uv run bls-api data CUUR0000SA0,LNS14000000 --start 2015 --out cpi_unrate.csv

# The latest observation of each
uv run bls-api latest CUUR0000SA0,LNS14000000
```

A bare output filename is written into the repo's `outputs/` folder (its
contents are gitignored). Pass a path with a directory to write elsewhere.

The package is not on PyPI. It depends on
[wrapkit](https://github.com/hmorao95/wrapkit), which is installed from GitHub
by tag, so install it from a clone (as above) or from GitHub:

```bash
uv add "bls-api @ git+https://github.com/hmorao95/bls-api@v0.1.0"
uv add "bls-api[polars] @ git+https://github.com/hmorao95/bls-api@v0.1.0"  # polars output
```

### Registration key

Without a key the client uses the keyless limits. A free key raises them
twentyfold and unlocks calculations, annual averages and catalog data.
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

# With a key: changes, annual averages, catalog metadata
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
| `date` | first day of the period (annual averages: 1 January) |
| `series_id` | the BLS series id |
| `frequency` | `monthly`, `quarterly`, `semiannual`, `annual` or `annual_average` |
| `year`, `period`, `period_name` | as BLS gives them (`2025`, `M10`, `October`) |
| `value` | the value; missing where BLS writes `-` (not published) |
| `footnotes` | `code: text` pairs joined by `"; "`, such as `P: preliminary` |
| `net_change_1` ... `pct_change_12` | with `calculations=True` (key) |

Period codes: `M01`-`M12` are months, `Q01`-`Q04` quarters, `S01`-`S02`
halves and `A01` the year; `M13`, `Q05` and `S03` are annual averages. A code
BLS adds later keeps its row with a missing `date` and `frequency`.

Without `start` and `end` the last three years are fetched (the API's own
default). A series BLS does not know adds no rows; BLS's message ("Series
does not exist ...") is logged as a warning. Calculations, annual averages
and catalog data need a key: without one the client raises `ValueError`
instead of letting BLS drop them silently. Some keyless answers still carry
`M13` annual averages, which then appear with frequency `annual_average`.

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
or footnote counts as a revision. Use the same series and options on every
run.

## Downloads and memory

Nothing is stored on disk except what you write: every call goes to the API,
so asking for the same series twice sends the queries twice. One client keeps
the catalog metadata of the series it has seen in memory. The only file the
client keeps is the daily-quota ledger (request times only, no data; see
below).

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
how many queries of the call were sent. Processes running at the same time do
not lock the ledger, so they can undercount. Other users of the same address
(or key) also count at BLS but not in this ledger.

BLS's own refusals are not retried: HTTP 429 ("too many requests") and the
HTTP 200 answer whose message says the daily threshold has been reached both
raise `QuotaExhausted` at once (BLS may block users who exceed or circumvent
its limits). Server errors (500, 502, 503, 504) and dropped connections are
retried with backoff; a numeric `Retry-After` on a 503 is waited out in full
up to 120 s. Keyless and keyed clients keep separate request histories, so a
process using both can send up to two requests per 0.2 s.

## Command line

```bash
uv run bls-api data CUUR0000SA0,LNS14000000 --start 2015
uv run bls-api data CUUR0000SA0 --start 2000 --end 2025 --tidy --out cpi.parquet
uv run bls-api data CUUR0000SA0 --start 2020 --calculations --annual-average   # key
uv run bls-api latest CUUR0000SA0,LNS14000000
uv run bls-api catalog CUUR0000SA0                                           # key
uv run bls-api surveys
uv run bls-api update-csv labour.csv LNS14000000,CES0000000001 --start 2000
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
uv run bls-api --log-level INFO data CUUR0000SA0
uv run bls-api --log-file run.log data CUUR0000SA0 --start 2000
```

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

In a clone, `uv sync` uses Python 3.12, set in `.python-version` (uv downloads
it if needed). On Windows, avoid 3.10 and 3.11 in a clone whose path has
non-ASCII characters, such as `C:\Users\João\...`: those versions read the
editable install's `.pth` file in the ANSI code page, so `import pybls` fails.
CI runs the checks on 3.10.

## Citation

If you use this wrapper, please cite it (see [CITATION.cff](CITATION.cff)):

> Morão, H. (2026). *bls-api* (v0.1.0) [Software].
> https://github.com/hmorao95/bls-api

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
  (read 5 December 2026) ask users to cite the date the data were retrieved,
  and to state: "BLS.gov cannot vouch for the data or analyses derived from
  these data after the data have been retrieved from BLS.gov." Content must
  not be modified, and BLS.gov must still be cited as the source. BLS may
  block users who exceed or circumvent its limits.

A credit line could read: *Source: U.S. Bureau of Labor Statistics, series
CUUR0000SA0, retrieved 5 December 2026 from the BLS Public Data API. BLS.gov
cannot vouch for the data or analyses derived from these data after the data
have been retrieved from BLS.gov.*

The test fixtures include two answers recorded from the API (public domain)
and synthetic answers (see `tests/fixtures/NOTICE.md`).

This is an independent project, not affiliated with or endorsed by the U.S.
Bureau of Labor Statistics.
