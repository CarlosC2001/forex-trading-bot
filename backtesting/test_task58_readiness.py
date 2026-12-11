import hashlib
import json
import logging
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import pandas as pd

from backtesting import task58_readiness as audit
from backtesting.diagnostics import tarea58_missing_readonly as focused
from backtesting.historical_time_normalization import TimeNormalizationError, replay_utc_axis
from backtesting.test_multi_symbol_readiness import api_mock, settings
from conservative_risk import count_scheduled_rollovers


class ArchivedStopsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        logging.getLogger("strategy").setLevel(logging.CRITICAL)
        root = audit.ROOT.parent
        sources = [root / "signals.csv", *audit.ROOT.glob("historical_sample_*/[A-Z]*_M15.csv")]
        cls.hashes_before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in sources}
        cls.results = dict(audit.run_archive_audit())
        cls.records = dict(audit.inspect_recorded_signals(root / "signals.csv"))

    def test_real_current_strategy_stops_with_rolling_production_window(self):
        counts = [(r["stats"]["BUY"]["signals"], r["stats"]["SELL"]["signals"]) for r in self.results.values()]
        self.assertEqual(counts, [(5, 1), (3, 0), (0, 0), (26, 32)])
        gbp = self.results["GBPUSD"]["signals"][0]
        self.assertEqual(gbp["direction"], "SELL")
        self.assertAlmostEqual(gbp["sl"], 1.3527279024239107, places=10)
        self.assertAlmostEqual(gbp["snapshot_adverse_plus_triple_usd_before_fees"], 1.73408, places=5)
        self.assertEqual(gbp["snapshot_volume_upper_bound_before_fees"], 0.01)
        jpy = self.results["USDJPY"]["signals"][0]
        self.assertGreater(jpy["distance_ticks"], 299)
        self.assertAlmostEqual(jpy["snapshot_adverse_usd"], 1.990112, places=5)
        btc = self.results["BTCUSD"]["stats"]
        self.assertEqual(sum(side["metrics"]["close_to_stop_price_only_usd"]["over_budget"]
                             for side in btc.values()), 44)
        self.assertEqual(sum(row["price_only_volume_upper_bound"] == 0
                             for row in self.results["BTCUSD"]["signals"]), 44)
        self.assertTrue(all("snapshot_gross_usd" not in row for row in self.results["BTCUSD"]["signals"]))

    def test_recorded_gold_stops_are_distinct_and_sources_unchanged(self):
        xau = self.records["XAUUSD"]
        self.assertEqual(sum(side["over_budget_price_only"] for side in xau.values()), 52)
        self.assertEqual(self.results["XAUUSD"]["signals"], [])
        self.assertEqual(self.hashes_before, {p: hashlib.sha256(p.read_bytes()).hexdigest()
                                             for p in self.hashes_before})

    def test_12_hour_calendar_uses_actual_weight_in_experimental_example(self):
        def units(start):
            return count_scheduled_rollovers(
                start.to_pydatetime(), (start + pd.Timedelta(hours=12)).to_pydatetime(),
                timezone_name="UTC", rollover_hour=22, rollover_minute=0,
                weekdays=(0, 1, 2, 3, 4), triple_weekday=2,
            )["weighted_units"]
        self.assertEqual(units(pd.Timestamp("2026-11-18T12:00Z")), 3)
        self.assertEqual(units(pd.Timestamp("2026-11-19T12:00Z")), 1)
        self.assertEqual(units(pd.Timestamp("2026-11-19T01:00Z")), 0)


class VerifiedOtherSymbolClockTests(unittest.TestCase):
    def test_symbol_scoped_date_ranges_shift_without_losing_epoch(self):
        raw = pd.Series(pd.to_datetime(["2026-10-30T23:59:00Z", "2026-11-02T00:00:00Z"]))
        frame = pd.DataFrame({"time_utc": raw, "time_epoch_s": raw.astype("int64") // 10**9})
        common = {"server": "ICMarketsSC-Demo", "symbol": "GBPUSD", "source": "mock verified broker intervals"}
        segments = [dict(common, raw_from="2026-10-30T00:00Z", raw_until_exclusive="2026-11-01T00:00Z", offset_hours=3),
                    dict(common, raw_from="2026-11-02T00:00Z", raw_until_exclusive="2026-11-04T00:00Z", offset_hours=2)]
        params = {"kind": "rates", "server": common["server"], "symbol": common["symbol"],
                  "clock": "verified_wall_epoch", "wall_ranges": segments}
        derived = replay_utc_axis(frame, **params)
        self.assertEqual(list(derived.server_utc_offset_hours), [3, 2])
        pd.testing.assert_series_equal(derived.time_epoch_s, frame.time_epoch_s)
        clock_gap = pd.Timestamp("2026-11-01T01:30Z")
        ambiguous = pd.DataFrame({"time_utc": [clock_gap], "time_epoch_s": [int(clock_gap.timestamp())]})
        with self.assertRaisesRegex(TimeNormalizationError, "ambiguous"):
            replay_utc_axis(ambiguous, **params)
        with self.assertRaisesRegex(TimeNormalizationError, "out-of-scope"):
            replay_utc_axis(frame, **dict(params, symbol="USDJPY"))
        touching = [segments[0], dict(segments[1], raw_from="2026-11-01T00:00Z")]
        with self.assertRaisesRegex(TimeNormalizationError, "offset change"):
            replay_utc_axis(frame, **dict(params, wall_ranges=touching))


class FocusedProbeTests(unittest.TestCase):
    def setUp(self):
        self.api = api_mock()
        self.cfg = settings()
        self.epoch = pd.Timestamp("2026-11-19T16:12:00Z").timestamp()
        self.ntp = {"estimated_epoch_at_receipt": self.epoch, "mono_at_receipt": 0.0, "source": "mock",
                    "round_trip_seconds": 0.16, "system_minus_independent_seconds": 0.1,
                    "estimated_utc_at_receipt": "2026-11-19T16:12:00Z"}

    def previous(self, symbol):
        return json.loads((audit.OBSERVATION / f"{symbol}.json").read_text(encoding="utf-8"))

    def test_unselected_BTC_never_changes_watchlist_or_fetches_ticks(self):
        check = self.previous("BTCUSD")
        self.api.symbol_info.side_effect = None
        self.api.symbol_info.return_value = type("Symbol", (), check["specification"])()
        report = {}
        with patch.object(focused.time, "monotonic", return_value=0):
            focused.check_symbol(self.api, self.cfg, "BTCUSD", self.ntp, check, report)
        self.assertEqual(report["status"], "available_but_not_selected")
        self.assertTrue(all(report["published_schedule_context"]["published_schedule_within_by_offset"].values()))
        self.api.symbol_info_tick.assert_not_called()
        self.api.symbol_select.assert_not_called()
        self.assertFalse(any(focused.btc_schedule_context(
            pd.Timestamp("2026-11-14T21:59:00Z").timestamp(), offset=2
        )["published_schedule_within_by_offset"].values()))

    def test_quote_diagnostics_preserve_late_ticks_and_missing_api_codes(self):
        from backtesting.test_multi_symbol_readiness import tick

        def capture():
            clock = iter(i / 2 for i in range(40))
            return focused.capture_missing_quotes(
                self.api, "BTCUSD", self.ntp, mono=lambda: next(clock),
                wall=lambda: self.epoch, sleep=lambda _: None,
            )

        self.api.symbol_info_tick.return_value = None
        self.api.last_error.return_value = (-4, "not exported")
        missed = capture()
        self.assertEqual(missed["status"], "api_error_or_quote_absent")
        self.assertEqual(missed["last_error_codes_for_misses"], [-4])
        self.api.symbol_info_tick.return_value = tick(self.epoch + 7200 - 40, 80000, 80005)
        repeated = capture()
        self.assertEqual(repeated["status"], "insufficient_advances")
        self.assertGreater(repeated["counters"]["repeated"], 0)
        self.assertGreater(repeated["possible_age_by_offset_seconds"][2], 40)

    def test_selected_btc_records_margins_and_compares_tiny_windows_without_signal(self):
        from backtesting.test_multi_symbol_readiness import tick

        previous = self.previous("BTCUSD")
        specs = dict(previous["specification"], select=True)
        self.api.symbol_info.side_effect = None
        self.api.symbol_info.return_value = type("Symbol", (), specs)()
        original = tick(self.epoch + 7200, 80000, 80005)
        sample = focused.probe.observed_tick(original, self.epoch, self.epoch)
        self.api.copy_rates_from_pos.return_value = ("mock bar history",)
        report = {}
        with (
            patch.object(focused.time, "monotonic", return_value=0),
            patch.object(focused, "capture_missing_quotes", return_value={
                "status": "advancing_and_offset_observed", "samples": [sample],
            }),
            patch.object(focused, "latest_m15_candidate", return_value=(None, {"verified_closed": True})),
        ):
            self.api.copy_ticks_range.side_effect = [[original], []]
            focused.check_symbol(self.api, self.cfg, "BTCUSD", self.ntp, previous, report)
        self.assertEqual(report["status"], "no_current_strategy_signal")
        self.assertEqual(report["historical_evidence"], "matched_live_epoch_and_flags")
        self.assertEqual(report["historical_windows"]["raw_epoch"]["rows"][0]["time_msc"], original["time_msc"])
        self.assertGreater(report["nominal_minimum_margin"]["BUY"]["margin_usd"], 0)
        for _, start, end, _ in (call.args for call in self.api.copy_ticks_range.call_args_list):
            self.assertEqual((end - start).total_seconds(), 2)
        self.api.order_calc_profit.assert_not_called()
        self.api.order_send.assert_not_called()

    def test_uses_recent_existing_specs_and_does_not_repeat_historical_windows(self):
        previous = self.previous("GBPUSD")
        self.api.copy_rates_from_pos.return_value = None
        self.api.last_error.return_value = (-4, "not exported")
        report = {}
        with (
            patch.object(focused.time, "monotonic", return_value=0),
            patch.object(focused, "capture_missing_quotes", return_value={
                "status": "advancing_and_offset_observed", "samples": previous["live_samples"],
            }),
        ):
            focused.check_symbol(self.api, self.cfg, "GBPUSD", self.ntp, previous, report)
        self.assertEqual(report["status"], "M15_query_failed")
        self.api.copy_ticks_range.assert_not_called()
        self.api.symbol_info.assert_not_called()
        self.api.order_send.assert_not_called()

    def test_m15_epoch_must_match_observed_bar_boundary_and_avoid_seasonal_transition(self):
        sample = self.previous("GBPUSD")["live_samples"][-1]
        end = pd.Timestamp(focused.latest_m15_cutoff(sample)) + pd.Timedelta(hours=2, minutes=15)
        raw = pd.date_range(end=end, periods=250, freq="15min")
        frame = pd.DataFrame({"time": [int(t.timestamp()) for t in raw], "tick_volume": 100,
                              "open": 1.31, "high": 1.32, "low": 1.30, "close": 1.31})
        signal, clock = focused.latest_m15_candidate(frame, "GBPUSD", sample)
        self.assertIsNone(signal)
        self.assertEqual(clock["latest_closed_utc"], focused.latest_m15_cutoff(sample).isoformat())
        self.assertEqual(clock["latest_closed_raw_epoch_s"], int(raw[-2].timestamp()))
        with self.assertRaisesRegex(ValueError, "latest_closed_M15"):
            focused.latest_m15_candidate(frame, "GBPUSD", {**sample, "offset_candidate_hours": 3})
        frame.loc[0, "time"] = int(pd.Timestamp("2026-11-01T01:00:00Z").timestamp())
        with self.assertRaisesRegex(ValueError, "seasonal_boundary"):
            focused.latest_m15_candidate(frame, "GBPUSD", sample)

    def test_current_strategy_stop_prices_use_one_spread_and_reject_unknown_costs(self):
        previous = self.previous("GBPUSD")
        sample = previous["live_samples"][-1]
        account = self.api.account_info.return_value
        out = focused.value_current_signal(self.api, "GBPUSD", previous["specification"], sample, account,
                                           {"signal": "BUY", "sl": 1.31100, "tp": 1.3130})
        self.assertAlmostEqual(out["cases"]["nominal"]["loss_usd"], 0.98, places=8)
        self.assertAlmostEqual(out["cases"]["illustrative_5_plus_5_points"]["loss_usd"], 1.08, places=8)
        self.assertIn("blocked", out["all_in_status"])
        self.api.order_send.assert_not_called()

    def test_missing_batch_keeps_symbols_isolated_and_blocks_wrong_account(self):
        with tempfile.TemporaryDirectory() as folder:
            def one_fails(api, cfg, symbol, ntp, previous, report):
                if symbol == "BTCUSD":
                    raise ValueError("mock BTC query error")
                report["status"] = "awaiting_current_signal"
            with patch.object(focused, "check_symbol", side_effect=one_fails):
                self.assertEqual(focused.collect_missing(self.api, self.cfg, Path(folder),
                                                         ntp_query=lambda: self.ntp), 0)
            result = json.loads((Path(folder) / "summary.json").read_text("utf-8"))
            self.assertEqual(result["symbols"]["BTCUSD"], "symbol_error")
            self.assertEqual(result["symbols"]["XAUUSD"], "awaiting_current_signal")
        with tempfile.TemporaryDirectory() as folder:
            self.api.account_info.return_value.login = 999
            ntp = Mock(return_value=self.ntp)
            self.assertEqual(focused.collect_missing(self.api, self.cfg, Path(folder), ntp_query=ntp), 2)
            ntp.assert_not_called()
        for name in ("order_send", "order_check", "login", "symbol_select"):
            getattr(self.api, name).assert_not_called()
