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
import io
import json
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import numpy as np

from demo_scripts.data_providers.assetfeed import assetfeed_data_provider_demo as demo

# Seven points which end the day before yesterday, the values are invented
DAYS = [date.today() - timedelta(days=offset) for offset in range(8, 1, -1)]
MENTIONS = [10, 20, 30, 40, 50, 60, 70]
SENTIMENT = [41, 42, 43, 44, 45, 46, 47]


class TestAssetFeedDataProviderDemo(unittest.TestCase):

    def setUp(self) -> None:
        self.requests = []
        self.values = {"mentions": list(MENTIONS), "index": list(SENTIMENT)}
        patcher = patch.object(demo, "urlopen", self._urlopen)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _urlopen(self, request, timeout=None):
        self.requests.append(request)
        kind = parse_qs(urlsplit(request.full_url).query)["kind"][0]
        series = [{"date": day.isoformat(), "value": value} for day, value in zip(DAYS, self.values[kind])]
        return io.BytesIO(json.dumps({"success": True, "data": {"series": series}, "meta": None}).encode())

    def _history(self, data_provider, ticker):
        return data_provider.get_history(ticker, demo.FIELD_NAMES, data_provider.start_date, data_provider.end_date)

    def test_asks_for_seven_days_of_both_series_for_every_ticker(self):
        demo.load_data_provider(demo.TICKERS, "test-key")

        queries = [{key: value[0] for key, value in parse_qs(urlsplit(r.full_url).query).items()}
                   for r in self.requests]
        self.assertEqual(queries, [
            {"class": "stock", "identifier": "AAPL", "kind": "mentions", "days": "7"},
            {"class": "stock", "identifier": "AAPL", "kind": "index", "days": "7"},
            {"class": "crypto", "identifier": "bitcoin", "kind": "mentions", "days": "7"},
            {"class": "crypto", "identifier": "bitcoin", "kind": "index", "days": "7"},
        ])
        for request in self.requests:
            self.assertTrue(request.full_url.startswith("https://api.assetfeed.com/api/v2/get_chart_data?"))
            self.assertEqual(request.get_header("Authorization"), "Bearer test-key")
            # the key must not be forwarded if the server redirects
            self.assertNotIn("Authorization", request.headers)

    def test_get_history_returns_the_seven_received_points(self):
        data_provider = demo.load_data_provider(demo.TICKERS, "test-key")

        history = self._history(data_provider, demo.TICKERS[0])

        self.assertEqual(list(history.index), [datetime.combine(day, datetime.min.time()) for day in DAYS])
        self.assertEqual(list(history["mentions"]), MENTIONS)
        self.assertEqual(list(history["sentiment_index"]), SENTIMENT)
        self.assertEqual(data_provider.end_date.date(), date.today() - timedelta(days=2))

    def test_null_values_stay_missing_and_are_not_turned_into_zeros(self):
        self.values["index"][3] = None
        self.values["index"][6] = None

        history = self._history(demo.load_data_provider(demo.TICKERS, "test-key"), demo.TICKERS[1])

        self.assertEqual(len(history), 7)
        self.assertEqual(list(np.flatnonzero(history["sentiment_index"].isna())), [3, 6])
        self.assertNotIn(0, list(history["sentiment_index"]))
        self.assertEqual(list(history["mentions"]), MENTIONS)

    def test_empty_response_raises_a_clear_error(self):
        self.values = {"mentions": [], "index": []}

        with self.assertRaisesRegex(ValueError, "no data"):
            demo.load_data_provider(demo.TICKERS, "test-key")

    def test_main_needs_a_key(self):
        with patch.dict("os.environ", {}, clear=True), self.assertRaisesRegex(SystemExit, "ASSETFEED_API_KEY"):
            demo.main()
        self.assertEqual(self.requests, [])

    def test_main_prints_both_tickers(self):
        with patch.dict("os.environ", {"ASSETFEED_API_KEY": "test-key"}), \
                patch("sys.stdout", new_callable=io.StringIO) as stdout:
            demo.main()

        output = stdout.getvalue()
        for text in ("AAPL", "bitcoin", "mentions", "sentiment_index", DAYS[-1].isoformat()):
            self.assertIn(text, output)

    def test_days_can_be_raised_with_assetfeed_days(self):
        with patch.dict("os.environ", {"ASSETFEED_API_KEY": "test-key", "ASSETFEED_DAYS": "30"}), \
                patch("sys.stdout", new_callable=io.StringIO):
            demo.main()

        self.assertEqual({parse_qs(urlsplit(r.full_url).query)["days"][0] for r in self.requests}, {"30"})

    def test_unsupported_number_of_days_is_refused_before_any_request(self):
        with patch.dict("os.environ", {"ASSETFEED_API_KEY": "test-key", "ASSETFEED_DAYS": "10"}), \
                self.assertRaisesRegex(SystemExit, "ASSETFEED_DAYS must be one of 3, 7, 14"):
            demo.main()
        self.assertEqual(self.requests, [])

    def test_key_and_limit_errors_are_explained(self):
        cases = {401: "rejected the key", 403: "does not allow 7 days", 402: "request limit of the key is reached",
                 429: "request limit of the key is reached", 500: "HTTP 500"}
        for code, message in cases.items():
            error = HTTPError("https://api.assetfeed.com", code, "error", {}, None)
            with self.subTest(code=code), patch.object(demo, "urlopen", side_effect=error), \
                    patch.dict("os.environ", {"ASSETFEED_API_KEY": "test-key"}, clear=True), \
                    self.assertRaisesRegex(SystemExit, message):
                demo.main()


if __name__ == '__main__':
    unittest.main()
