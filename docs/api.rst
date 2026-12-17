API reference
=============

Every name below is also importable from :mod:`pybls` itself
(``from pybls import BLS``).

Client (``pybls.client``)
-------------------------

.. autoclass:: pybls.client.BLS
   :members:
   :undoc-members:
   :show-inheritance:
   :exclude-members: distribution, project_url, default_base_url,
      default_timeout, rate_limit, default_rate, throttle_key, retry_policy,
      logger, error_class, key_env, key_params, key_required,
      key_header, missing_key_message, response_encoding, default_cache_ttl,
      force_user_agent

Errors (``pybls.exceptions``)
-----------------------------

.. autoexception:: pybls.exceptions.BLSError

.. autoexception:: pybls.exceptions.QuotaExhausted
   :no-index:

Constants
---------

.. data:: pybls.client.BASE_URL

   Root of the BLS Public Data API v2, ``https://api.bls.gov/publicAPI/v2/``.

.. data:: pybls.client.DATA_URL

   The time-series data endpoint, ``https://api.bls.gov/publicAPI/v2/timeseries/data/``.

.. data:: pybls.client.RATE_LIMIT

   The limit without a key: one request every 0.2 s, 25 queries a day.

.. data:: pybls.client.RATE_LIMIT_KEYED

   The limit with a key: one request every 0.2 s, 500 queries a day.

.. data:: pybls.client.MAX_SERIES

   Series per query without a key (25).

.. data:: pybls.client.MAX_SERIES_KEYED

   Series per query with a key (50).

.. data:: pybls.client.MAX_YEARS

   Years per query without a key (10).

.. data:: pybls.client.MAX_YEARS_KEYED

   Years per query with a key (20).

Helper modules
--------------

These modules hold the client's pure helpers (no HTTP); their functions are
private.

.. automodule:: pybls.arguments

.. automodule:: pybls.parsing

.. automodule:: pybls.incremental

Command line (``pybls.cli``)
----------------------------

.. autofunction:: pybls.cli.cli

.. autofunction:: pybls.cli.main
