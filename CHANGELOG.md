# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com),
and this project adheres to [Semantic Versioning](https://semver.org).

## [Unreleased]

### Changed

- Require wrapkit 0.7 (`wrapkit>=0.7,<0.8`).
- Require wrapkit 0.6 (`wrapkit>=0.6,<0.7`), whose `write_frame`
  refuses Excel output to a `.xls` name instead of writing an `.xlsx`
  workbook under it.
- Code moved to the standard wrapper layout: `core.py` is split into `client.py` (`BLS`, the limits and caps), `exceptions.py` (`BLSError`), `arguments.py` (series ids and years), `parsing.py` (period codes and frames), `incremental.py` (`update_csv` helpers) and `cli.py` (the Fire CLI). The console script now targets `pybls.cli:cli`, and `pybls.__version__` gives the version. Public imports from `pybls` and the `pybls-client` command are unchanged.
- Renamed to `pybls-client` (was `pybls-api`): the PyPI distribution and the repository (and the console command, where it carried the old name). The import package is unchanged.
- Published to PyPI as `pybls-client`; wrapkit now comes from PyPI.
- Python 3.12 is the minimum supported version (3.10 reached end of life in
  October 2026). CI runs on 3.12.
- Lock refreshed; soupsieve 4.x (security fixes).
- Maintenance: pre-commit hooks are pinned to commit SHAs and also check
  `pyproject.toml`, `uv.lock` and the GitHub workflows; `.editorconfig`, a
  pull-request template and "Writing for human readers" and "Code review"
  sections in `AGENTS.md` are added. No change to the package.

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

[Unreleased]: https://github.com/hmorao95/pybls-client/commits/main
