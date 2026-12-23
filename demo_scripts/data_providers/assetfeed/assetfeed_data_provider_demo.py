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
from datetime import datetime
from typing import Dict, Sequence
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import numpy as np

from qf_lib.common.enums.frequency import Frequency
from qf_lib.common.enums.security_type import SecurityType
from qf_lib.common.tickers.tickers import Ticker
from qf_lib.containers.qf_data_array import QFDataArray
from qf_lib.data_providers.preset_data_provider import PresetDataProvider

"""
The purpose of this script is to show how to use the PresetDataProvider with series which are not prices. It downloads
the daily number of mentions and the Sentiment Index (0 = very bearish, 100 = very bullish) of a stock and a coin from
the AssetFeed API, puts them into a QFDataArray and reads them back with get_history.

Set the ASSETFEED_API_KEY environment variable before running it. It asks for 7 days; set ASSETFEED_DAYS (3, 7, 14, 30,
90, 180 or 365) to ask for another period, if your key allows it. The API is described at
https://assetfeed.com/market-data/api?utm_source=github&utm_medium=pr&utm_campaign=integrations&utm_content=qf-lib

The data arrives with a delay, so the latest day can be the day before yesterday. A day without a value stays NaN.
The data contains no prices and is not a trading signal.
"""

API_URL = "https://api.assetfeed.com/api/v2/get_chart_data"
DAYS = 7
ALLOWED_DAYS = (3, 7, 14, 30, 90, 180, 365)
# Field name in the data bundle -> series kind in the AssetFeed API
FIELD_KINDS = {"mentions": "mentions", "sentiment_index": "index"}
FIELD_NAMES = list(FIELD_KINDS)


class AssetFeedTicker(Ticker):
    """ Stock (e.g. 'AAPL') or cryptocurrency (e.g. 'bitcoin') as identified by AssetFeed. """

    def __init__(self, ticker: str, security_type: SecurityType = SecurityType.STOCK):
        super().__init__(ticker, security_type, point_value=1)

    @classmethod
    def from_string(cls, ticker_str):
        if isinstance(ticker_str, str):
            return cls(ticker_str)
        return [cls(t) for t in ticker_str]

    @property
    def asset_class(self) -> str:
        return "crypto" if self.security_type == SecurityType.CRYPTO else "stock"


TICKERS = [AssetFeedTicker("AAPL"), AssetFeedTicker("bitcoin", SecurityType.CRYPTO)]


def download_series(ticker: AssetFeedTicker, kind: str, api_key: str, days: int = DAYS) -> Dict[datetime, float]:
    query = urlencode({"class": ticker.asset_class, "identifier": ticker.ticker, "kind": kind, "days": days})
    request = Request("{}?{}".format(API_URL, query), headers={"User-Agent": "qf-lib-demo"})
    # An unredirected header is not sent again if the server redirects to another address
    request.add_unredirected_header("Authorization", "Bearer {}".format(api_key))

    try:
        with urlopen(request, timeout=30) as response:
            series = json.load(response)["data"]["series"]
    except HTTPError as error:
        if error.code == 401:
            message = "AssetFeed rejected the key. Check ASSETFEED_API_KEY."
        elif error.code == 403:
            message = "The key does not allow {} days of history. Lower ASSETFEED_DAYS.".format(days)
        elif error.code in (402, 429):
            message = "The request limit of the key is reached. Try again later."
        else:
            message = "AssetFeed request failed with HTTP {}.".format(error.code)
        raise SystemExit(message) from None

    return {datetime.strptime(point["date"], "%Y-%m-%d"): np.nan if point["value"] is None else point["value"]
            for point in series}


def load_data_provider(tickers: Sequence[AssetFeedTicker], api_key: str, days: int = DAYS) -> PresetDataProvider:
    series = {(ticker, field): download_series(ticker, kind, api_key, days)
              for ticker in tickers for field, kind in FIELD_KINDS.items()}

    # The dates come from the responses, as the latest day with data is earlier than today
    dates = sorted(set().union(*series.values()))
    if not dates:
        raise ValueError("AssetFeed returned no data points")

    values = [[[series[ticker, field].get(date, np.nan) for field in FIELD_NAMES] for ticker in tickers]
              for date in dates]
    data_array = QFDataArray.create(dates, tickers, FIELD_NAMES, data=np.array(values, dtype=float))

    return PresetDataProvider(data_array, start_date=dates[0], end_date=dates[-1], frequency=Frequency.DAILY)


def main():
    api_key = os.environ.get("ASSETFEED_API_KEY")
    if not api_key:
        raise SystemExit("Set the ASSETFEED_API_KEY environment variable to run this demo.")

    days = os.environ.get("ASSETFEED_DAYS") or str(DAYS)
    if days not in map(str, ALLOWED_DAYS):
        raise SystemExit("ASSETFEED_DAYS must be one of {}.".format(", ".join(map(str, ALLOWED_DAYS))))

    data_provider = load_data_provider(TICKERS, api_key, int(days))

    for ticker in TICKERS:
        history = data_provider.get_history(ticker, FIELD_NAMES, data_provider.start_date, data_provider.end_date)
        print("\n{}".format(ticker.ticker))
        print(history)


if __name__ == '__main__':
    main()
