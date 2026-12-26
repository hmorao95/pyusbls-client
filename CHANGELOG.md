# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com),
and this project adheres to [Semantic Versioning](https://semver.org).

## [Unreleased]

## [0.2.0] - 2026-12-26

### Fixed

- A series added to an existing file got only the five years of the look-back
  from `update_csv` and `update-csv`, without a message, and later runs never
  filled the gap. It is now fetched from the first year stored in the file. The
  same happened to a series that had no data on the first run, and to the annual
  figures when `annual_average=True` was first passed on a later run. 0.1.0 has
  the fault, and a later run cannot tell such a gap from a short series. **If you
  added a series or the annual figures to a file**, re-fetch the whole file once
  with this version, naming all its series and the options you use for it:
  `update_csv(path, series, lookback_years=200)`, or
  `update-csv PATH SERIES --lookback-years 200` on the command line, which has no
  option for the annual figures. Or delete the file and run the first command
  again. If this needs more queries than a day allows, do it for some of the
  series at a time.
- The same `update_csv` or `update-csv` call, run twice, could add years from
  before the first run's `start` and report them as new: the first run without
  `start` stores three years, the look-back read five. It now stops at the first
  year stored in the file. The values in such a file are right; delete the rows
  before your `start` if you do not want them.
- A snapshot (`WRAPKIT_SNAPSHOT=record`) made with a key could not be replayed
  without one: a span over ten years or a list over 25 series raised
  `SnapshotMiss`, and calculations, annual figures and catalog data asked for a
  key. A snapshot made without a key failed in the same way for a reader who had
  one. Both now replay. Snapshots recorded with 0.1.0 work as they are.
- A call that needs more queries than the daily quota has left, such as 60 series
  from 1939 without a key (27 queries, 25 a day), sent all that were left, raised
  `QuotaExhausted` and returned nothing. It now raises `QuotaExhausted` before
  the first query and gives both numbers. Queries that leave the last 24 hours
  while the call runs are not held against it, so a job that runs at the same
  hour every day and needs more than half of the quota still works.
- `update-csv --start` was ignored when the file existed without rows (empty, or
  with a header only), so the first run stored three years. It now counts until
  the file holds rows.
- The command line printed large values rounded when they stood in a column with
  small ones: an employment of 157,300,476 came out as `1.573005e+08`. Every
  digit is now printed, and no zeros are added to give a column the same number
  of decimals (`4.0`, not `4.000`). Files written with `--out` were always exact;
  text copied or redirected from the screen is not.

### Changed

- `lookback_years` no longer reaches back before the first year stored in the
  file. Pass an earlier `start` to `update_csv` once for that.
- `update_csv` and `update-csv` ask for a series that BLS has no data for from the
  first year stored in the file, on every run: 12 queries in a file from 1913, of
  the 25 a day without a key. A warning names the series and the number of
  queries. Leave such a series out.
- `uv.lock` moves to wrapkit 0.11.8.

### Documentation

- The README and the docstrings called `M13`, `Q05` and `S03` annual averages.
  BLS calls them "Annual", and for flows they are the total of the year: hires
  in 2023 are 70,343 thousand under the frequency `annual_average`, where the
  average month has 5,862 thousand. The README, the docstrings and the help text
  now say so. The label and the values are unchanged, so no file needs to be
  fetched again; check results that took such a figure for a monthly average.
- `update_csv` re-reads five years, but BLS moves the index of its productivity
  and cost series to a new base year every few years and at times revises them
  back to 1947. A file with such a series (`PRS85006093`, say) then holds two
  bases, with a jump where they meet, and BLS's answer gives no sign of it. The
  README and the docstring now say so, and the README how to check a file.
  Re-fetch such a file whole after each of these releases, with
  `lookback_years=200` or `--lookback-years 200`.
- The README said that some answers to queries without a key carry annual figures.
  They do so only when the query asks for them, which the client does with a key
  only. BLS's documentation asks for a key for them; in December 2026 BLS also
  sent them without one.

## [0.1.0] - 2026-12-20

The first release on PyPI (`pip install pyusbls-client`).

### Changed

- The first release on PyPI, published as `pyusbls-client` because PyPI
  refused `pybls-client` as too similar to the existing `pybls`: the
  distribution, the repository (hmorao95/pyusbls-client), the console script
  and the User-Agent are renamed from `pybls-client` to `pyusbls-client`; the
  import name `pybls` is unchanged. Publishing a GitHub release now builds the
  package and uploads it to PyPI as `pyusbls-client` (Trusted Publishing, from
  the release tag only, after checking that the tag and the package versions
  agree); there is no manual trigger. The docs are published to
  <https://hmorao95.github.io/pyusbls-client/> from `main`, instead of only
  being built in CI. The README installs with `pip install pyusbls-client`,
  shows the clone-and-`uv sync` steps for working on the code, puts the CI
  and Docs badges first, gains a Documentation section and gives the version
  date of the API's terms of service (last modified 30 August 2023).
- `update_csv` now runs on wrapkit's shared update,
  `wrapkit.incremental.update_frame`, instead of chaining its steps here. What
  it adds, keeps and returns is unchanged, and so are the look-back window,
  the empty-fetch handling and the CLI's status line, but:
  - the first run's file is now sorted by the key (series, year as a number
    and period; in the tidy shape series, frequency and date), as later runs
    already were (it used to keep the fetch order);
  - a stored file with other columns (the other shape, other calculations)
    raises `wrapkit.incremental.SchemaChangeError` instead of being merged
    into a mixed file.
- Every import carries a comment on what the module uses it for, and every
  docstring summary starts with "This module", "This class", "This method" or
  "This function".
- Require wrapkit 0.11 (`wrapkit>=0.11,<0.12`). `BLS` subclasses `BaseClient`,
  so every answer is now recorded with its time and hashes and the client can
  record and replay snapshots. Files it writes through
  `wrapkit.io.write_frame` are now the same bytes on every run and operating
  system (CSV with `\n` line endings).
- Require wrapkit 0.9 (`wrapkit>=0.9,<0.10`).
- Require wrapkit 0.8 (`wrapkit>=0.8,<0.9`).
- `BLS` is built on wrapkit's `BaseClient` (`wrapkit.client`), which now
  provides the session, the User-Agent, the timeout, the throttle (still the
  keyed or keyless limit and daily ledger), the retries and the key's
  masking; this needs wrapkit 0.7 (`wrapkit>=0.7,<0.8`). Data queries are
  POSTs through wrapkit's retry loop instead of one of their own. The
  constructor, methods, return values, errors and their messages, the key's
  handling (read from `BLS_API_KEY`, sent only in the POST body), `repr`,
  the limits and the CLI are unchanged. Small differences:
  - the User-Agent names the installed version (`pyusbls-client/0.1.0`; it
    said `0.1`), and it is added to each request instead of being stored in
    the headers of the session the client creates;
  - a session passed in keeps its own User-Agent, as before, but one that
    carries only the stock `python-requests` User-Agent now sends the
    client's;
  - an SSL error other than a failed certificate check (a handshake cut
    short) is now retried like a dropped connection; a failed certificate
    check still fails at once;
  - each request is logged at DEBUG before it is sent (`POST 1 series
    2020-2020`, without the body or the key), each answer at DEBUG with its
    time (`HTTP 200 for ... in 0.31s`), and a `Retry-After` too long to wait
    out is logged as a warning, as GET requests already were;
  - a transport error is re-raised as the same `requests` exception type,
    without the original chained to it;
  - `api_key` and `session` are read-only properties (they were plain
    attributes), and the client gains `user_agent`, `base_url` and `retries`
    attributes, a `close()` method and `with` support (closing a session it
    created, never one passed in).
- Require wrapkit 0.7 (`wrapkit>=0.7,<0.8`).
- Require wrapkit 0.6 (`wrapkit>=0.6,<0.7`), whose `write_frame`
  refuses Excel output to a `.xls` name instead of writing an `.xlsx`
  workbook under it.
- Code moved to the standard wrapper layout: `core.py` is split into `client.py` (`BLS`, the limits and caps), `exceptions.py` (`BLSError`), `arguments.py` (series ids and years), `parsing.py` (period codes and frames), `incremental.py` (`update_csv` helpers) and `cli.py` (the Fire CLI). The console script now targets `pybls.cli:cli`, and `pybls.__version__` gives the version. Public imports from `pybls` and the `pybls-client` command are unchanged.
- Renamed to `pybls-client` (was `pybls-api`): the PyPI distribution and the repository (and the console command, where it carried the old name). The import package is unchanged.
- wrapkit now comes from PyPI.
- Python 3.12 is the minimum supported version (3.10 reached end of life in
  October 2026).
- Lock refreshed; soupsieve 4.x (security fixes).
- Maintenance: pre-commit hooks are pinned to commit SHAs and also check
  `pyproject.toml`, `uv.lock` and the GitHub workflows; `.editorconfig`, a
  pull-request template and "Writing for human readers" and "Code review"
  sections in `AGENTS.md` are added. No change to the package.
- CI also runs the tests on Python 3.13 (a `test` job on 3.12 and 3.13), so
  every Python version the classifiers claim is tested.

### Added

- `BLS` client for the BLS Public Data API v2, with an optional registration
  key from `BLS_API_KEY`.
- `BLS.get_data`: any number of series over any span of years, split into
  queries of at most 25 series and 10 years (50 and 20 with a key); dates
  from the BLS period codes (`M01`-`M12`, `M13`, `Q01`-`Q05`, `S01`-`S03`,
  `A01`), footnotes kept, values BLS writes as `-` read as missing; optional
  net and percent changes, annual averages and catalog metadata (with a key);
  the tidy shape shared with the sibling wrappers; polars output.
- `BLS.latest`, `BLS.catalog`, `BLS.surveys`.
- `to_csv`, `to_excel`, `to_parquet`, `to_json`, `new_observations` and
  `update_csv` (incremental, with a five-year look-back for revisions).
- Request limits from the BLS FAQ (read 2026-12-05): 25 queries a day
  without a key and 500 with one, counted over a rolling 24 hours in two
  separate ledgers; one request every 0.2 s (50 per 10 seconds). A 429 and
  BLS's "daily threshold" message raise `QuotaExhausted` and are not retried.
- The `bls-api` command-line interface: `data`, `latest`, `catalog`,
  `surveys`, `update-csv`.

### Security

- GitHub Actions are pinned to commit SHAs, checkouts no longer keep the
  token, workflows get a read-only token by default (the Pages deploy job
  alone can write), and Dependabot waits seven days before proposing a
  new release.
- wrapkit is now required at `>=0.5,<0.6` (was `>=0.4,<0.5`, locked at
  0.4.0) for its security fixes. Excel output (`to_excel`, `--out` with
  an `.xlsx` file) stores API text that starts with `=`, in cells and
  column names, as text instead of a live formula that ran when the file
  was opened. The console and `--log-file` handlers mask the API key in
  records from loggers below `pybls` too. A CLI error outside the expected
  ones prints its traceback masked and exits 1, instead of reaching
  Python's own handler, which printed it unmasked.

[Unreleased]: https://github.com/hmorao95/pyusbls-client/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/hmorao95/pyusbls-client/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/hmorao95/pyusbls-client/releases/tag/v0.1.0
