# Test fixtures

- `data_keyless.json` and `surveys.json` are real answers of the BLS Public
  Data API v2, recorded on 5 December 2026 without a registration key and
  kept whole (not trimmed). `data_keyless.json` answers a POST to
  `timeseries/data/` for `CUUR0000SA0`, `LNS14000000`, `CES0000000001X` (an id
  that does not exist), `PRS85006092` and `APU000074714`, 2025-2026, with
  `catalog`, `calculations` and `annualaverage` asked for. Without a key BLS
  disabled the catalog and the calculations, as its messages say, but sent the
  annual figures. `surveys.json` answers a GET of `surveys`.
- `data_keyed.json` is synthetic: it copies the shape of a keyed answer
  (catalog metadata, net and percent changes, annual averages, footnotes, a
  missing value written `-`), with made-up series ids (`XXSYN...`), values and
  catalog fields.
- `quota_exceeded.json` and `invalid_key.json` are synthetic error answers
  with the status and message BLS gives when the daily threshold is reached
  and when a key is invalid.

Source: U.S. Bureau of Labor Statistics, https://www.bls.gov/developers/.
BLS material "is in the public domain"
(https://www.bls.gov/opub/copyright-information.htm, read 5 December 2026), so
the recorded answers may be redistributed. BLS.gov cannot vouch for the data
or analyses derived from these data after the data have been retrieved from
BLS.gov.
