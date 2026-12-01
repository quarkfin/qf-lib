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
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

import numpy as np
import pandas as pd

from qf_lib.common.enums.frequency import Frequency
from qf_lib.common.tickers.tickers import BloombergTicker
from qf_lib.common.utils.dateutils.timer import SettableTimer
from qf_lib.containers.dataframe.qf_dataframe import QFDataFrame
from qf_lib.containers.qf_data_array import QFDataArray
from qf_lib.containers.series.qf_series import QFSeries
from qf_lib.data_providers import AdanosDataProvider, AdanosTicker
from qf_lib.data_providers.abstract_price_data_provider import AbstractPriceDataProvider
from qf_lib.data_providers.data_provider import DataProvider


class TestAdanosDataProvider(TestCase):

    def setUp(self):
        patcher = patch("qf_lib.data_providers.adanos.adanos_data_provider.urlopen")
        self.http = patcher.start()
        self.addCleanup(patcher.stop)
        self.timer = SettableTimer(datetime(2026, 5, 4, 12))
        self.provider = AdanosDataProvider(api_key="synthetic-test-key", timer=self.timer)
        self.start_date = datetime(2026, 5, 1)
        self.end_date = datetime(2026, 5, 3)
        self.ticker = AdanosTicker("AAPL")

    def respond(self, payload):
        self.http.return_value.__enter__.return_value.read.return_value = json.dumps(payload).encode("utf-8")

    def history(self, fields="sentiment_score", **kwargs):
        return self.provider.get_history(self.ticker, fields, self.start_date, self.end_date, **kwargs)

    def test_native_series_reaches_rolling_research_consumer(self):
        self.respond({"ticker": "AAPL", "found": True, "daily_trend": [
            {"date": "2026-05-03", "sentiment_score": 0.6},
            {"date": "2026-05-01", "sentiment_score": 0.2},
            {"date": "2026-05-02", "sentiment_score": -0.2},
        ]})
        result = self.history()
        self.assertIsInstance(self.provider, DataProvider)
        self.assertNotIsInstance(self.provider, AbstractPriceDataProvider)
        self.assertFalse(hasattr(self.provider, "get_price"))
        self.assertIs(type(result), QFSeries)
        self.assertEqual(result.name, "AAPL")
        self.assertEqual(result.index.name, "dates")
        self.assertIsNone(result.index.tz)
        self.assertEqual(result.tolist(), [0.2, -0.2, 0.6])
        rolling = result.rolling_window(2, np.mean)
        self.assertIs(type(rolling), QFSeries)
        np.testing.assert_allclose(rolling.dropna().values, [0.0, 0.2])
        self.assertEqual(rolling.dropna().index.tolist(), [datetime(2026, 5, 2), self.end_date])

    def test_daily_rows_do_not_borrow_period_metrics(self):
        self.respond({"found": True, "sentiment_score": 0.9, "buzz_score": 80, "daily_trend": [
            {"date": "2026-05-01", "mentions": 4},
            {"date": "2026-05-02", "mentions": 0, "sentiment_score": None, "buzz_score": None},
            {"date": "2026-05-03", "mentions": 6, "sentiment_score": 0.0, "buzz_score": 0.0},
        ]})
        result = self.history(["mentions", "sentiment_score", "buzz_score"])
        self.assertIs(type(result), QFDataFrame)
        self.assertEqual(result.columns.tolist(), ["mentions", "sentiment_score", "buzz_score"])
        np.testing.assert_allclose(result.values, [[4, np.nan, np.nan], [0, np.nan, np.nan], [6, 0, 0]], equal_nan=True)
        self.assertEqual(result["mentions"].sum(), 10)
        self.assertEqual(result["sentiment_score"].count(), 1)

    def test_summary_is_not_a_daily_observation(self):
        for daily in [[], None]:
            with self.subTest(daily=daily):
                self.respond({"found": True, "sentiment_score": 0.9, "daily_trend": daily,
                              "history": [{"date": "2026-05-01", "sentiment_score": 0.8}]})
                result = self.history()
                self.assertIs(type(result), QFSeries)
                self.assertTrue(result.empty)

    def test_returned_daily_dates_are_bounded(self):
        self.respond({"found": True, "daily_trend": [
            {"date": "2026-04-30", "mentions": 99},
            {"date": "2026-05-01", "mentions": 4},
            {"date": "2026-05-04", "mentions": 99},
        ]})
        result = self.history("mentions")
        self.assertEqual(result.index.tolist(), [self.start_date])
        self.assertEqual(result.tolist(), [4])

    def test_all_native_squeeze_shapes(self):
        tickers = [AdanosTicker("MSFT"), self.ticker]
        fields = ["mentions", "sentiment_score"]
        self.respond({"found": True, "daily_trend": [
            {"date": "2026-05-01", "mentions": 4, "sentiment_score": 0.2},
            {"date": "2026-05-02", "mentions": 6, "sentiment_score": -0.4},
        ]})
        cases = [
            (self.ticker, "mentions", self.start_date, float, None, 4),
            (self.ticker, fields, self.start_date, QFSeries, (2,), [4, 0.2]),
            (tickers, "mentions", self.start_date, QFSeries, (2,), [4, 4]),
            (tickers, fields, self.start_date, QFDataFrame, (2, 2), [[4, 0.2], [4, 0.2]]),
            (self.ticker, "mentions", self.end_date, QFSeries, (2,), [4, 6]),
            (self.ticker, fields, self.end_date, QFDataFrame, (2, 2), [[4, 0.2], [6, -0.4]]),
            (tickers, "mentions", self.end_date, QFDataFrame, (2, 2), [[4, 4], [6, 6]]),
            (tickers, fields, self.end_date, QFDataArray, (2, 2, 2), [[[4, 0.2], [4, 0.2]], [[6, -0.4], [6, -0.4]]]),
        ]
        for requested_tickers, requested_fields, end, result_type, shape, expected in cases:
            with self.subTest(tickers=requested_tickers, fields=requested_fields, end=end):
                result = self.provider.get_history(requested_tickers, requested_fields, self.start_date, end)
                self.assertIs(type(result), result_type)
                if shape is None:
                    self.assertEqual(result, expected)
                else:
                    self.assertEqual(result.shape, shape)
                    np.testing.assert_allclose(result.values, expected)
                if result_type is QFDataArray:
                    self.assertEqual(result.dims, ("dates", "tickers", "fields"))
                    self.assertEqual(result.tickers.values.tolist(), tickers)
                    self.assertEqual(result.fields.values.tolist(), fields)
                    selected = result.sel(tickers=self.ticker, fields="sentiment_score").to_pandas()
                    np.testing.assert_allclose(selected.values, [0.2, -0.4])
                elif result_type is QFDataFrame and end == self.start_date:
                    self.assertEqual(result.index.tolist(), tickers)
                    self.assertEqual(result.columns.tolist(), fields)

    def test_missing_ticker_and_null_metrics_remain_missing(self):
        def response(request, **kwargs):
            ticker = urlsplit(request.full_url).path.rsplit("/", 1)[-1]
            self.respond({"found": ticker == "AAPL", "daily_trend": [
                {"date": "2026-05-01", "sentiment_score": None},
                {"date": "2026-05-02", "sentiment_score": 0.2},
            ]})
            return self.http.return_value

        self.http.side_effect = response
        result = self.provider.get_history([AdanosTicker("MSFT"), self.ticker], "sentiment_score",
                                           self.start_date, self.end_date)
        self.assertIs(type(result), QFDataFrame)
        self.assertEqual(result.columns.tolist(), [AdanosTicker("MSFT"), self.ticker])
        self.assertEqual(result.index.tolist(), [datetime(2026, 5, 2)])
        np.testing.assert_allclose(result.values, [[np.nan, 0.2]], equal_nan=True)

    def test_native_cube_aligns_distinct_tickers_and_dates(self):
        def response(request, **kwargs):
            ticker = urlsplit(request.full_url).path.rsplit("/", 1)[-1]
            payloads = {
                "AAPL": {"found": True, "daily_trend": [{"date": "2026-05-01", "mentions": 4, "sentiment_score": 0.2}]},
                "MSFT": {"found": True, "daily_trend": [{"date": "2026-05-02", "mentions": 6, "sentiment_score": -0.4}]},
            }
            self.respond(payloads[ticker])
            return self.http.return_value

        self.http.side_effect = response
        result = self.provider.get_history([AdanosTicker("MSFT"), self.ticker], ["sentiment_score", "mentions"],
                                           self.start_date, self.end_date)
        self.assertIs(type(result), QFDataArray)
        np.testing.assert_allclose(result.values, [[[np.nan, np.nan], [0.2, 4]], [[-0.4, 6], [np.nan, np.nan]]],
                                   equal_nan=True)
        self.assertEqual(result.sel(tickers=AdanosTicker("MSFT"), fields="mentions").sum().item(), 6)

    def test_empty_scalar_and_list_results_follow_native_convention(self):
        self.respond({"found": False})
        scalar = self.provider.get_history(self.ticker, "mentions", self.end_date, self.end_date)
        self.assertTrue(pd.isna(scalar))
        array = self.provider.get_history([self.ticker], ["mentions"], self.start_date, self.end_date)
        self.assertIs(type(array), QFDataArray)
        self.assertEqual(array.size, 0)
        self.assertEqual(array.tickers.values.tolist(), [self.ticker])
        self.assertEqual(array.fields.values.tolist(), ["mentions"])

    def test_unknown_ticker_404_returns_native_empty_results(self):
        self.http.side_effect = HTTPError("https://synthetic.invalid", 404, "Synthetic failure", {}, None)
        result = self.history()
        self.assertIs(type(result), QFSeries)
        self.assertTrue(result.empty)
        scalar = self.provider.get_history(self.ticker, "mentions", self.end_date, self.end_date)
        self.assertTrue(pd.isna(scalar))
        array = self.provider.get_history([self.ticker], ["mentions"], self.start_date, self.end_date)
        self.assertIs(type(array), QFDataArray)
        self.assertEqual(array.size, 0)
        self.assertEqual(array.tickers.values.tolist(), [self.ticker])
        self.assertEqual(array.fields.values.tolist(), ["mentions"])

    def test_unknown_ticker_404_does_not_discard_valid_batch_values(self):
        def response(request, **kwargs):
            if urlsplit(request.full_url).path.endswith("/UNKNOWN"):
                raise HTTPError(request.full_url, 404, "Synthetic failure", {}, None)
            self.respond({"found": True, "daily_trend": [{"date": "2026-05-01", "mentions": 4}]})
            return self.http.return_value

        self.http.side_effect = response
        tickers = [AdanosTicker("UNKNOWN"), self.ticker]
        result = self.provider.get_history(tickers, "mentions", self.start_date, self.end_date)
        self.assertIs(type(result), QFDataFrame)
        self.assertEqual(result.columns.tolist(), tickers)
        self.assertEqual(result.index.tolist(), [self.start_date])
        np.testing.assert_allclose(result.values, [[np.nan, 4]], equal_nan=True)
        self.assertEqual(result[self.ticker].sum(), 4)

    def test_sources_preserve_exact_identifiers_and_daily_metrics(self):
        cases = [("reddit", "BRK.A", "mentions"), ("x", "BRK-B", "mentions"),
                 ("news", "ABX.DE", "mentions"), ("polymarket", "BNY", "trade_count")]
        for source, identifier, volume_field in cases:
            with self.subTest(source=source):
                provider = AdanosDataProvider(api_key="synthetic-test-key", source=source, timer=self.timer, timeout=7)
                fields = ["sentiment_score", "buzz_score", "bullish_pct", "bearish_pct", volume_field]
                self.respond({"found": True, "daily_trend": [{"date": "2026-05-01", volume_field: 4,
                              "sentiment_score": 0.25, "buzz_score": 44, "bullish_pct": 60, "bearish_pct": 20}]})
                result = provider.get_history(AdanosTicker(identifier), fields, self.start_date, self.start_date)
                self.assertIs(type(result), QFSeries)
                self.assertEqual(result.index.tolist(), fields)
                self.assertEqual(result.tolist(), [0.25, 44, 60, 20, 4])
                request = self.http.call_args.args[0]
                url = urlsplit(request.full_url)
                self.assertEqual(url.netloc, "api.adanos.com")
                self.assertEqual(url.path, "/{}/stocks/v1/stock/{}".format(source, identifier))
                self.assertEqual(parse_qs(url.query), {"from": ["2026-05-01"], "to": ["2026-05-01"]})
                self.assertEqual(request.get_header("X-api-key"), "synthetic-test-key")
                self.assertEqual(self.http.call_args.kwargs["timeout"], 7)

    def test_identifier_is_one_encoded_path_segment(self):
        self.respond({"found": False})
        self.provider.get_history(AdanosTicker("A/B?C"), "mentions", self.start_date, self.end_date)
        self.assertEqual(urlsplit(self.http.call_args.args[0].full_url).path, "/reddit/stocks/v1/stock/A%2FB%3FC")

    def test_utc_conversion_precedes_date_selection(self):
        self.respond({"found": True, "daily_trend": [{"date": "2026-05-01", "mentions": 4}]})
        east = timezone(timedelta(hours=2))
        west = timezone(timedelta(hours=-3))
        result = self.provider.get_history(self.ticker, "mentions", datetime(2026, 5, 2, 0, 30, tzinfo=east),
                                           datetime(2026, 5, 1, 20, 30, tzinfo=west))
        self.assertEqual(result, 4)
        self.assertEqual(parse_qs(urlsplit(self.http.call_args.args[0].full_url).query),
                         {"from": ["2026-05-01"], "to": ["2026-05-01"]})

    def test_timer_cutoff_and_opt_in_partial_day(self):
        self.timer.set_current_time(datetime(2026, 5, 3, 0, 30, tzinfo=timezone(timedelta(hours=2))))
        self.respond({"found": True, "daily_trend": [
            {"date": "2026-05-01", "mentions": 4},
            {"date": "2026-05-02", "mentions": 6},
            {"date": "2026-05-03", "mentions": 99},
        ]})
        result = self.provider.get_history(self.ticker, "mentions", self.start_date)
        self.assertEqual(result.tolist(), [4])
        self.assertEqual(parse_qs(urlsplit(self.http.call_args.args[0].full_url).query)["to"], ["2026-05-01"])
        result = self.provider.get_history(self.ticker, "mentions", self.start_date, look_ahead_bias=True)
        self.assertEqual(result.tolist(), [4, 6])

    def test_no_completed_requested_date_skips_http(self):
        self.timer.set_current_time(self.start_date)
        result = self.history()
        self.assertTrue(result.empty)
        self.http.assert_not_called()

    def test_invalid_requests_fail_before_http(self):
        cases = [
            (self.ticker, "sentiment_score", self.end_date, self.start_date, {}),
            (BloombergTicker("BNY US Equity"), "sentiment_score", self.start_date, self.end_date, {}),
            (self.ticker, "close", self.start_date, self.end_date, {}),
            (self.ticker, "trend", self.start_date, self.end_date, {}),
            (self.ticker, "market_count", self.start_date, self.end_date, {}),
            ([], "mentions", self.start_date, self.end_date, {}),
            (self.ticker, [], self.start_date, self.end_date, {}),
            (self.ticker, "mentions", self.start_date, self.end_date, {"frequency": Frequency.WEEKLY}),
        ]
        for tickers, fields, start, end, kwargs in cases:
            with self.subTest(tickers=tickers, fields=fields, kwargs=kwargs):
                with self.assertRaises(ValueError):
                    self.provider.get_history(tickers, fields, start, end, **kwargs)
        self.provider = AdanosDataProvider(api_key="synthetic-test-key", source="polymarket", timer=self.timer)
        with self.assertRaises(ValueError):
            self.history("mentions")
        self.http.assert_not_called()

    def test_auth_source_and_ticker_construction(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ValueError):
                AdanosDataProvider()
        with patch.dict(os.environ, {"ADANOS_API_KEY": "synthetic-env-key"}, clear=True):
            provider = AdanosDataProvider()
            self.respond({"found": False})
            provider.get_history(self.ticker, "mentions", self.start_date, self.end_date)
            self.assertEqual(self.http.call_args.args[0].get_header("X-api-key"), "synthetic-env-key")
        with self.assertRaises(ValueError):
            AdanosDataProvider(api_key="synthetic-test-key", source="crypto")
        for value in ["", " ", None]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                AdanosTicker(value)
        self.assertEqual(AdanosTicker.from_string(" bny "), AdanosTicker("BNY"))
        self.assertEqual(AdanosTicker.from_string(["aapl", "bny"]), [self.ticker, AdanosTicker("BNY")])

    def test_transport_and_decode_errors_propagate(self):
        for error in [HTTPError("https://synthetic.invalid", code, "Synthetic failure", {}, None)
                      for code in [401, 403, 422, 429, 503]] + [URLError("synthetic failure"), TimeoutError()]:
            with self.subTest(error=type(error), code=getattr(error, "code", None)):
                self.http.side_effect = error
                with self.assertRaises(type(error)):
                    self.history()
        self.http.side_effect = None
        self.http.return_value.__enter__.return_value.read.return_value = b"not JSON"
        with self.assertRaises(json.JSONDecodeError):
            self.history()
