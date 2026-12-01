data_providers
******************
.. currentmodule:: qf_lib.data_providers
   
**Data Provider classes**

.. autosummary::	
    :nosignatures:
    :toctree: _autosummary
    :template: short_class.rst

    data_provider.DataProvider
    abstract_price_data_provider.AbstractPriceDataProvider
    futures_data_provider.FuturesDataProvider
    preset_data_provider.PresetDataProvider
    prefetching_data_provider.PrefetchingDataProvider
    adanos.adanos_data_provider.AdanosDataProvider
    binance_dp.binance_data_provider.BinanceDataProvider
    bloomberg.bloomberg_data_provider.BloombergDataProvider
    bloomberg_dl.bloomberg_dl_data_provider.BloombergDLDataProvider
    csv.csv_data_provider.CSVDataProvider
    haver.haver_data_provider.HaverDataProvider
    portara.portara_data_provider.PortaraDataProvider
    quandl.quandl_data_provider.QuandlDataProvider
    yfinance.yfinance_data_provider.YFinanceDataProvider
    alpaca_py.alpaca_data_provider.AlpacaDataProvider

.. automodule:: qf_lib.data_providers.helpers
    :autosummary:
    :members:

Adanos sentiment research
========================

:class:`~qf_lib.data_providers.adanos.adanos_data_provider.AdanosDataProvider`
is an optional source of daily stock sentiment and attention data. It requires an
API key, supplied as ``api_key`` or through ``ADANOS_API_KEY``. It uses
``https://api.adanos.com`` by default and adds no package dependencies.

This provider implements ``DataProvider``, not ``AbstractPriceDataProvider``.
Sentiment and attention are not OHLCV prices. Do not use this provider as a
backtest's price feed or with ``PresetDataProvider`` or ``PrefetchingDataProvider``.
No default provider, strategy, portfolio, or execution behavior changes.

Use ``AdanosTicker`` with the exact identifier accepted by the selected source.
Reddit and X accept stock symbols such as ``AAPL`` and ``BRK.A``. News uses company
keys such as ``BRK`` or ``ABX.DE``. Polymarket uses Graph company keys such as
``BNY`` and ETF product keys such as ``EWG``. Obtain identifiers from the selected
source's ``/search`` endpoint before requesting history. Listing aliases, share
classes, cashtags, and venue suffixes are not interchangeable across sources.
The provider does not infer a key from a Bloomberg or other vendor ticker.
The API validates identifiers. Unknown identifiers return native missing data.
Other errors propagate to the caller.

``get_history`` accepts the daily numeric fields ``sentiment_score``,
``buzz_score``, ``bullish_pct``, ``bearish_pct``, and ``mentions`` for ``reddit``,
``x``, and ``news``. For ``polymarket``, use ``trade_count`` instead of ``mentions``.
Only ``daily_trend`` values are returned. Period summaries and current snapshots
never fill daily rows. Null and absent metrics remain ``NaN``. Native container
normalization drops dates where every requested value is missing. Zero remains
zero. ``found: false`` or an absent daily series produces an empty native result.

Both date bounds are inclusive UTC dates. Naive datetimes mean UTC. Aware
datetimes convert to UTC before selecting their date. Requests always send
explicit ``from`` and ``to`` parameters. When ``end_date`` is omitted, the provider
uses the current UTC date. With the default ``look_ahead_bias=False``, the upper
bound is capped at yesterday UTC according to the provider timer. Set the flag
to ``True`` to include the partial current UTC day.

.. warning::

    Date-filtered historical data is not a historical known-at or point-in-time
    archive. Aggregates can change after their labelled date. Excluding the
    current UTC day or applying a next-day lag does not remove this look-ahead
    risk. Use independently timestamped snapshots when a study requires historical
    availability guarantees. This provider is for research without those guarantees.

The returned generic ``QFSeries``, ``QFDataFrame``, and ``QFDataArray`` use the
native ``DataProvider`` shape rules. Scalar ticker, field, and date arguments
squeeze their respective dimensions. One ticker, field, and date returns a
scalar. The date index is UTC-labelled and timezone-naive for QF-Lib compatibility.
For example, the following computes a rolling research statistic, not a price
return or a trading signal.

.. code-block:: python

    from datetime import datetime, timedelta, timezone
    import numpy as np
    from qf_lib.data_providers.adanos import AdanosDataProvider, AdanosTicker

    provider = AdanosDataProvider(source="reddit")
    end_date = datetime.now(timezone.utc) - timedelta(days=1)
    start_date = end_date - timedelta(days=2)
    sentiment = provider.get_history(
        AdanosTicker("AAPL"), "sentiment_score", start_date, end_date,
    )
    rolling_sentiment = sentiment.rolling_window(2, np.mean)

An unknown identifier's HTTP 404 produces the native empty result, or a missing
column alongside valid tickers in a batch. Authentication, malformed-identifier,
quota, retention, other HTTP, transport, timeout, and JSON errors propagate.
The provider does not retry or replace failures with zeros.
Its HTTP timeout defaults to 30 seconds. The API key must allow the requested
source and historical window. Tests use synthetic responses and require no key.

.. autoclass:: qf_lib.data_providers.adanos.adanos_ticker.AdanosTicker
    :members: from_string


