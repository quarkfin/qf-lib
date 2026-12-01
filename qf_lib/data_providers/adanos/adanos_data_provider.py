#     Copyright 2016-present CERN – European Organization for Nuclear Research
#
#     Licensed under the Apache License, Version 2.0 (the "License");
#     you may not use this file except in compliance with the License.
#     You may obtain a copy of the License at
#
#         http://www.apache.org/licenses/LICENSE-2.0
#
#     Unless required by applicable law or agreed to in writing, software
#     distributed under the License is distributed on an "AS IS" BASIS,
#     WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
#     See the License for the specific language governing permissions and
#     limitations under the License.

import json
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Sequence, Set, Type, Union
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

import pandas as pd

from qf_lib.common.enums.frequency import Frequency
from qf_lib.common.tickers.tickers import Ticker
from qf_lib.common.utils.dateutils.timer import RealTimer, Timer
from qf_lib.common.utils.miscellaneous.to_list_conversion import convert_to_list
from qf_lib.containers.dataframe.qf_dataframe import QFDataFrame
from qf_lib.containers.qf_data_array import QFDataArray
from qf_lib.containers.series.qf_series import QFSeries
from qf_lib.data_providers.data_provider import DataProvider
from qf_lib.data_providers.adanos.adanos_ticker import AdanosTicker
from qf_lib.data_providers.helpers import normalize_data_array, tickers_dict_to_data_array


class AdanosDataProvider(DataProvider):
    """
    Optional DataProvider for Adanos Market Sentiment API stock sentiment data.

    The provider exposes Adanos sentiment values as alternative data fields through the standard get_history()
    interface. It is intentionally separate from AbstractPriceDataProvider because Adanos does not provide OHLCV
    prices.

    Parameters
    ----------
    api_key
        Adanos API key. If omitted, the provider reads ADANOS_API_KEY from the environment.
    source
        Adanos stock sentiment source: reddit, x, news or polymarket.
    base_url
        API base URL. Defaults to https://api.adanos.com.
    timeout
        HTTP timeout in seconds.

    Examples
    --------
    >>> from datetime import datetime, timedelta, timezone
    >>> from qf_lib.data_providers.adanos import AdanosDataProvider, AdanosTicker
    >>> provider = AdanosDataProvider(source="reddit")
    >>> end_date = datetime.now(timezone.utc) - timedelta(days=1)
    >>> start_date = end_date - timedelta(days=2)
    >>> sentiment = provider.get_history(AdanosTicker("TSLA"), "sentiment_score",
    ...                                  start_date, end_date)

    Notes
    -----
    This is research data, not a point-in-time archive. Historical aggregates can change after their labelled date.
    Neither date filtering nor excluding the current UTC day guarantees historical known-at availability or removes
    look-ahead bias. Keep independently timestamped snapshots for studies that need such guarantees.
    """

    _DIRECTION_FIELDS = ("sentiment_score", "buzz_score", "bullish_pct", "bearish_pct")
    _SOURCE_FIELDS = {
        "reddit": _DIRECTION_FIELDS + ("mentions",),
        "x": _DIRECTION_FIELDS + ("mentions",),
        "news": _DIRECTION_FIELDS + ("mentions",),
        "polymarket": _DIRECTION_FIELDS + ("trade_count",),
    }
    _SOURCE_PATHS = {
        "reddit": "/reddit/stocks/v1/stock/{ticker}",
        "x": "/x/stocks/v1/stock/{ticker}",
        "news": "/news/stocks/v1/stock/{ticker}",
        "polymarket": "/polymarket/stocks/v1/stock/{ticker}",
    }

    def __init__(
            self, api_key: Optional[str] = None, source: str = "reddit", base_url: str = "https://api.adanos.com",
            timeout: int = 30, timer: Optional[Timer] = None):
        super().__init__(timer)
        self.api_key = api_key or os.environ.get("ADANOS_API_KEY")
        if not self.api_key:
            raise ValueError("AdanosDataProvider requires an api_key or ADANOS_API_KEY environment variable.")

        source = source.lower()
        if source not in self._SOURCE_PATHS:
            raise ValueError("Unsupported Adanos source '{}'. Supported sources are: {}.".format(
                source, ", ".join(sorted(self._SOURCE_PATHS.keys()))))

        self.source = source
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.frequency = Frequency.DAILY

    def get_history(
            self, tickers: Union[Ticker, Sequence[Ticker]], fields: Union[str, Sequence[str]],
            start_date: datetime, end_date: datetime = None, frequency: Frequency = None,
            look_ahead_bias: bool = False, **kwargs) -> Union[QFSeries, QFDataFrame, QFDataArray, float]:
        """
        Gets daily Adanos sentiment attributes for the requested stock tickers.

        Fields are sentiment_score, buzz_score, bullish_pct, bearish_pct, and mentions for Reddit, X and News.
        Polymarket has trade_count instead of mentions. Only daily_trend observations are returned; period summaries
        never fill missing daily values. Null or absent metrics remain NaN. Native normalization drops all-null dates.

        Supply AdanosTicker identifiers for the selected source. Reddit and X use stock symbols. News uses company
        keys and Polymarket uses Graph company/product keys. No Bloomberg or listing-symbol conversion is performed.

        Date bounds are inclusive UTC dates. Naive datetimes mean UTC; aware datetimes convert to UTC first.
        With look_ahead_bias=False, end_date is capped at yesterday UTC according to the provider timer. This is only
        a date cutoff, not a point-in-time guarantee. Set look_ahead_bias=True to include a partial current UTC day.
        Missing end_date uses the current UTC date, subject to that cutoff.

        Scalar arguments squeeze their dimensions using the native DataProvider convention, including a float for
        one ticker, field and date. Unknown tickers (HTTP 404) return native missing data. Other HTTP, timeout and
        JSON errors propagate to the caller. No retries are performed.
        """
        frequency = frequency or self.frequency
        if frequency != Frequency.DAILY:
            raise ValueError("AdanosDataProvider supports daily sentiment data only.")

        tickers, got_single_ticker = convert_to_list(tickers, Ticker)
        fields, got_single_field = convert_to_list(fields, str)
        if not tickers or not fields:
            raise ValueError("At least one AdanosTicker and field are required.")
        if any(field not in self._SOURCE_FIELDS[self.source] for field in fields):
            raise ValueError("Unsupported daily field for Adanos source '{}'. Choose from {}.".format(
                self.source, ", ".join(self._SOURCE_FIELDS[self.source])))
        for ticker in tickers:
            if not isinstance(ticker, AdanosTicker):
                raise ValueError("Use AdanosTicker with the selected source's exact stock identifier.")

        now = datetime.now(timezone.utc) if isinstance(self.timer, RealTimer) else self.timer.now()
        today = self._utc_day(now)
        start_date = self._utc_day(start_date)
        end_date = self._utc_day(end_date) if end_date is not None else today
        if start_date > end_date:
            raise ValueError("start_date must not be after end_date in UTC.")
        got_single_date = start_date == end_date
        if not look_ahead_bias:
            end_date = min(end_date, today - timedelta(days=1))

        tickers_data_dict = {}
        if start_date <= end_date:
            for ticker in tickers:
                try:
                    payload = self._get_stock_sentiment(ticker.as_string(), start_date, end_date)
                except HTTPError as error:
                    if error.code != 404:
                        raise
                    error.close()
                    continue
                ticker_df = self._payload_to_dataframe(payload, fields, start_date, end_date)
                if not ticker_df.empty:
                    tickers_data_dict[ticker] = ticker_df

        data_array = tickers_dict_to_data_array(tickers_data_dict, tickers, fields)
        return normalize_data_array(data_array, tickers, fields, got_single_date, got_single_ticker, got_single_field)

    def supported_ticker_types(self) -> Set[Type[Ticker]]:
        return {AdanosTicker}

    def _get_stock_sentiment(self, ticker_symbol: str, start_date: datetime, end_date: datetime) -> Dict[str, Any]:
        path = self._SOURCE_PATHS[self.source].format(ticker=quote(ticker_symbol, safe=""))
        params = {
            "from": start_date.date().isoformat(),
            "to": end_date.date().isoformat(),
        }
        return self._request_json(path, params)

    def _request_json(self, path: str, params: Dict[str, str]) -> Dict[str, Any]:
        url = "{}{}?{}".format(self.base_url, path, urlencode(params))
        request = Request(url, headers={
            "Accept": "application/json",
            "User-Agent": "qf-lib-adanos-data-provider",
            "X-API-Key": self.api_key,
        })
        with urlopen(request, timeout=self.timeout) as response:
            return json.loads(response.read().decode("utf-8"))

    @classmethod
    def _payload_to_dataframe(cls, payload: Dict[str, Any], fields: Sequence[str],
                              start_date: datetime, end_date: datetime) -> QFDataFrame:
        if payload.get("found") is False:
            return QFDataFrame(columns=fields)

        rows = {}
        for item in payload.get("daily_trend") or []:
            date = cls._utc_day(item["date"])
            if start_date <= date <= end_date:
                rows[date] = {field: item.get(field) for field in fields}
        return QFDataFrame.from_dict(rows, orient="index", dtype=float).reindex(columns=fields).sort_index()

    @staticmethod
    def _utc_day(value: Union[str, datetime]) -> datetime:
        if value is None:
            raise ValueError("A valid UTC date is required.")
        timestamp = pd.Timestamp(value)
        if pd.isna(timestamp):
            raise ValueError("A valid UTC date is required.")
        if timestamp.tzinfo is not None:
            timestamp = timestamp.tz_convert("UTC").tz_localize(None)
        return timestamp.normalize().to_pydatetime()
