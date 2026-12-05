API reference
=============

Client
------

.. autoclass:: pybls.BLS
   :members:
   :undoc-members:
   :show-inheritance:

.. autoexception:: pybls.BLSError

.. autoexception:: pybls.QuotaExhausted
   :no-index:

Constants
---------

.. data:: pybls.BASE_URL

   Root of the BLS Public Data API v2, ``https://api.bls.gov/publicAPI/v2/``.

.. data:: pybls.DATA_URL

   The time-series data endpoint, ``https://api.bls.gov/publicAPI/v2/timeseries/data/``.

.. data:: pybls.RATE_LIMIT

   The limit without a key: one request every 0.2 s, 25 queries a day.

.. data:: pybls.RATE_LIMIT_KEYED

   The limit with a key: one request every 0.2 s, 500 queries a day.

.. data:: pybls.MAX_SERIES

   Series per query without a key (25).

.. data:: pybls.MAX_SERIES_KEYED

   Series per query with a key (50).

.. data:: pybls.MAX_YEARS

   Years per query without a key (10).

.. data:: pybls.MAX_YEARS_KEYED

   Years per query with a key (20).

Command line
------------

.. autofunction:: pybls.main
