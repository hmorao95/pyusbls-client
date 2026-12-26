# Agent guide

Instructions for AI coding agents working in this repository. Human contributors
may find it useful too.

## What this is

`pyusbls-client` (import package `pybls`) is a small, typed Python wrapper around the
U.S. Bureau of Labor Statistics (BLS) Public Data API v2. It fetches any
number of series over any span of years, splitting the request into queries
under the API's per-query caps and counting each against the daily quota;
returns pandas or polars DataFrames with a date parsed from the BLS period
code and the footnotes kept; gives the latest observation, catalog metadata
and the survey list; keeps CSV extracts current incrementally; and has a
python-fire CLI. The registration key is optional (`BLS_API_KEY`).

Layout:

- `src/pybls/`: the package.
  - `__init__.py` re-exports the public names and defines `__version__`.
  - `client.py`: the `BLS` client, the limits and caps, the answer checks;
    the only module that makes HTTP requests.
  - `exceptions.py`: `BLSError` (and wrapkit's `QuotaExhausted`, re-exported).
  - `arguments.py`: series ids, years and the per-query chunks.
  - `parsing.py`: period codes, footnotes, observations and the frames.
  - `incremental.py`: the series and dates a CSV holds, for `update_csv`.
  - `cli.py`: the Fire CLI, `main()` and `cli()`, the console-script entry
    point (`pyusbls-client = "pybls.cli:cli"`).
  - `__main__.py` enables `python -m pybls`.
  `client` may import the helper modules, never `cli`.
- `tests/`: pytest suite on recorded and synthetic BLS answers
  (`tests/fixtures/`, see its `NOTICE.md`), one `test_<module>.py` per module,
  shared fakes in `tests/fakes.py`, the live test in `test_live.py`. No
  network.
- `outputs/`: default destination for CLI extracts (contents gitignored).
- `docs/`: Sphinx site (MyST pages, autodoc API reference), built by
  `.github/workflows/docs.yml`; the site deploys to GitHub Pages,
  https://hmorao95.github.io/pyusbls-client/, from `main`.

Shared plumbing comes from [`wrapkit`](https://github.com/hmorao95/wrapkit),
a PyPI dependency (`wrapkit>=0.11,<0.12`): the client base class
(`wrapkit.client.BaseClient`: the session, `close` and `with`, the
User-Agent, the timeout, the throttle, the retries and the key's masking), the
package logger, key redaction, CLI logging and `run()`, `RateLimit` /
`RetryPolicy`, the tidy and polars helpers, the incremental-update
helpers and `write_frame`. Fix shared bugs there, release it to PyPI, then bump
the requirement here.

## BLS limits and quirks (keep handling them)

- Limits (https://www.bls.gov/developers/api_faqs.htm, read 2026-12-05):
  without a key 25 queries a day, 25 series and 10 years per query; with a
  key 500 queries a day, 50 series and 20 years per query; both 50 requests
  per 10 seconds. They are `RATE_LIMIT`, `RATE_LIMIT_KEYED`, `MAX_SERIES*`
  and `MAX_YEARS*` in `client.py`; keep the README's "Request limits" in step.
- Every request waits on one `Throttle` built with the client's limit and
  key `api.bls.gov` (no key) or `api.bls.gov-keyed` (key). The two keys keep
  the two daily ledgers apart: BLS counts keyless queries per address and
  keyed ones per key, and one shared ledger would apply the keyless 25.
  `_need_quota` refuses a call that needs more queries than are left before it
  sends the first. It leaves out the queries that drop out of the 24 hours while
  the call runs; without that, a daily job that uses more than half of the quota
  would be refused every other day.
- `BLS` declares its settings as `BaseClient` class attributes
  (`force_user_agent = False`, so a caller's session keeps its own
  User-Agent) and overrides documented hooks: `_resolve_key` (an empty
  `api_key` still reads `BLS_API_KEY`), `_rate_limit` and `_throttle_key`
  (the keyed or keyless limit and ledger), `_check` (`_http_error`),
  `_decode_json` (the not-JSON `BLSError`) and `_repr_fields`
  (`BLS(keyed=..., timeout=...)`). Data queries are POSTs sent with
  `_send("POST", ...)`, so they share wrapkit's retry loop with the GETs. Only
  5xx answers and dropped connections are retried (a failed certificate check
  is not). A 429 is never retried (no
  short wait resets a daily quota) and raises `QuotaExhausted`.
- BLS refuses queries with HTTP 200: `status` is `REQUEST_NOT_PROCESSED` or
  `REQUEST_FAILED` and `message` says why. The daily-threshold message raises
  `QuotaExhausted`; key problems say keys are renewed once a year. Messages
  of a successful answer (unknown series, years without data) are logged as
  warnings.
- Calculations, annual figures and catalog data need a key by BLS's
  documentation: the client raises `ValueError` without one. BLS leaves the
  calculations and the catalog out of a keyless answer, with a message, but it
  sent annual figures to keyless queries that asked for them (5 and 25 December
  2026), not to one that did not.
- A replayed snapshot needs no key: `_need_key` lets keyed options through, and
  `_fetch` tries the caps of the other kind of client (with a key or without)
  when the snapshot lacks a query, since the caps decide how a request is split.
- BLS writes `-` for a value it did not publish (October 2025 CPI, after the
  lapse in appropriations), with an explanatory footnote: the value is NaN
  and the row is kept.
- `update_csv` re-reads five years, which covers the yearly revision of
  seasonally adjusted data but not a new base year of the productivity and cost
  indexes. The answer has no unit or base, so this is documented, not detected.
- Annual figures (`M13`, `Q05`, `S03`) are dated 1 January with frequency
  `annual_average`, so they never collide with the first period of a year. The
  label is wrong for flows: BLS calls the figure only "Annual", and it is the
  total of the year for hires, separations and new work stoppages. The answer
  does not say which it is; the README and the docstrings do.

## Setup

```bash
uv sync
```

`.python-version` pins Python 3.12, the supported floor, locally. CI sets
`UV_PYTHON` for each job: 3.12 for the checks, 3.12 and 3.13 for the
tests. The docs build (warnings are errors) runs in
`.github/workflows/docs.yml`; the site deploys to GitHub Pages
(https://hmorao95.github.io/pyusbls-client/) from `main`.

## Quality gate (must pass before every commit)

```bash
uv run ruff check .
uv run ruff format --check .
uv run codespell src tests docs README.md CHANGELOG.md
uv run deptry src
uv run interrogate -c pyproject.toml src tests         # docstring coverage >= 95%
uv run mypy                                             # strict
uv run ty check
uv run pytest                                           # coverage >= 95%; also pyproject == CITATION == README
uv run --group docs sphinx-build -W --keep-going -b html docs docs/_build/html
```

`uv run pytest -m live` runs one smoke test against the real API (one query
of the daily quota).

`uvx pre-commit run --all-files` runs the hooks in `.pre-commit-config.yaml`
(install them once with `uvx pre-commit install`). Besides ruff, codespell,
mypy and ty, they validate `pyproject.toml` (validate-pyproject), check that
`uv.lock` matches it (uv-lock) and check the workflows (zizmor, actionlint,
check-github-workflows). mypy and ty run through `uv run` at the locked
versions; every other hook is pinned to a commit SHA. Update them with
`uvx pre-commit autoupdate --freeze`, then set ruff and codespell back to the
versions in `uv.lock` if it moved them past those.

Do not weaken the gate to make it pass. Fix the code, or add a narrowly
scoped ignore with a comment explaining why.

## Conventions

- **Docstrings**: Google style with typed `Args:` / `Returns:` / `Raises:`.
- **Typing**: `mypy --strict`; `from __future__ import annotations`.
- **Exceptions**: assign the message to `msg`, then raise. API errors are
  `BLSError` (a `RuntimeError`); a used-up quota is wrapkit's
  `QuotaExhausted`.
- **HTTP**: data queries go through `BLS._post`, other calls through
  `BLS._get`; both send with `BaseClient._send`, whose `_check` hook raises
  for an HTTP error, and the module's `_check` reads BLS's refusals in the
  body. Tests stub the session.
- **Secrets**: the key travels in the POST body only, is registered with the
  redaction filter, and is never logged, shown in `repr` or written to a file.
- **No cache**: the client stores no answers on disk. Do not add a cache;
  files are written only by the exports the user asks for. The only memo is
  the per-client catalog metadata (`_catalog`), in memory. The daily-quota
  ledger (request times only) is wrapkit's.

## Tests

- Never hit the network: use `_FakeSession` / `_client` in
  `tests/fakes.py`. `_echo` answers any query with synthetic rows.
- `tests/conftest.py` records sleeps, resets the shared throttle, moves the
  quota ledger to a temporary folder (so no test counts against the real
  ledger) and unsets `BLS_API_KEY`.
- CLI tests drive fire directly: `fire.Fire(cli._Cli, command=[...])`; they
  patch `pybls.cli.BLS`.

## Citation and data terms

Keep `CITATION.cff` and the README citation in step with each release (the
author e-mail is the GitHub no-reply address), and keep the README "Data and
terms" section true: the MIT License covers the code only, BLS's public-domain
terms, credit line and disclaimer are stated, and nothing that BLS's terms
forbid redistributing is committed or shipped in the package.

## Writing for human readers

- Code comments, docstrings, docs, changelog entries, commit messages and PR
  descriptions are read later by someone who was not in the session that
  produced them. Write them for that reader.
- Base public text on the final code and on facts you checked. Lead with the
  behaviour a user sees, or the problem being fixed, then the implementation.
  Spell functions, files and parameters exactly as the code does.
- Leave out discarded approaches, intermediate edits, the tools and local
  commands used, branch or draft status and the session's history, unless the
  reader needs them to follow the change.
- A PR description says what changed and why. It does not list the checks CI
  runs; it does mention what CI cannot show, such as a run against the live
  API or a decision about the source's data terms.
- Keep existing comments that are still useful; change them only when the
  change makes them wrong.
- Before finishing, reread each text you changed as a reader without the
  session's context.

## Code review

- Review thoroughly: report bugs, regressions, missing or weak tests, unclear
  code, needless complexity and departures from this guide.
- Number the findings and order them from most to least severe. Cite the file
  and line for each, and say whether it blocks the merge.
- Review the change itself: leave pre-existing problems in code it does not
  touch out of it, and do not hold human authors to rules meant only for
  agents (committing as the repo owner, for example).

## Git and releases

- Work on a branch, open a PR, squash-merge once CI is green.
- Commit as the repo owner. Do not skip hooks.
- Releasing (SemVer): move `[Unreleased]` items under a dated section, bump
  the version in `pyproject.toml`, `src/pybls/__init__.py`, `CITATION.cff`,
  the README citation and `uv.lock`, then `git tag -a vX.Y.Z` and `gh release create vX.Y.Z`.
- A published GitHub release publishes to PyPI as `pyusbls-client`:
  `.github/workflows/publish.yml` (uv build + `uv publish` via PyPI Trusted
  Publishing, no token) runs on `release: published`, from the release tag, and
  first checks that the tag, `pyproject`, `CITATION` and `__version__` versions
  agree. It needs the `pypi` environment and the PyPI trusted publisher. PyPI
  refused the name `pybls-client` as too similar to the existing `pybls`.
