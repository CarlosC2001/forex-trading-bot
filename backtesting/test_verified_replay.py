from dataclasses import replace
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd

from backtesting import verified_replay as replay
from backtesting.engine import BacktestConfig, ExecutionModels, SymbolSpec, run_backtest, utc_risk_day
from backtesting.historical_time_normalization import TimeNormalizationError, replay_utc_axis
from backtesting.signals import SignalCandidate


T0 = pd.Timestamp("2026-09-01T00:00:00Z")
END = T0 + pd.Timedelta(hours=1)


def raw_epochs(times, *, ticks):
    stamps = [pd.Timestamp(at) for at in times]
    frame = pd.DataFrame(dict(time_epoch_s=[s.value // 10**9 for s in stamps],
                              time_utc=[s.isoformat() for s in stamps]))
    if ticks:
        frame["time_msc"] = [s.value // 10**6 for s in stamps]
    return frame


def attested(symbol="EURUSD", **fields):
    return dict(
        symbol=symbol, server=replay.SERVER, profile=replay.PROFILE, verified=True, source="mock evidence",
        as_of_utc="2026-11-19T00:00:00Z", effective_from_utc="2026-08-31T00:00:00Z",
        effective_to_utc="2026-09-02T00:00:00Z", **fields,
    )


def synthetic_prices(symbol="EURUSD", **extra):
    record = attested(symbol, input_quote_basis="raw", spread_model="embedded_in_bid_ask",
                      additional_spread_charge="0", markup_total="0.03", bid_decrement="0.01",
                      ask_increment="0.02", allocation_verified=True, allocation_source="mock bid and ask legs")
    record.update(extra)
    return record


def executable(ticks, evidence=None, symbol="EURUSD"):
    return replay.standard_price_view(ticks, symbol=symbol, tick_size=0.01,
                                      evidence=evidence or synthetic_prices(), start=T0, end=END)


def spec(symbol="EURUSD"):
    return SymbolSpec(symbol, 0.01, 0.01, 2, 0.01, 10, 0.01, 0, 0, 0, 2, 1)


def models():
    return ExecutionModels(
        profit=lambda _, direction, volume, entry, exit_price, at: (
            (exit_price - entry) * (1 if direction == "BUY" else -1) * volume * 1_000
        ),
        margin=lambda _, direction, volume, entry, at: volume * 200,
        swap=lambda _, direction, volume, opened, closed: -2 * volume,
        carry_reserve_per_lot=lambda _, direction, at: 5.0,
    )


class UtcAxisTests(unittest.TestCase):
    def normalize(self, frame, kind="ticks", symbol="EURUSD", server=replay.SERVER,
                  clock="eurusd_case_06494053"):
        return replay_utc_axis(frame, kind=kind, server=server, symbol=symbol, clock=clock)

    def test_day_month_and_risk_boundaries_use_normalized_instant(self):
        source = raw_epochs(["2026-10-01T02:59:59.900Z", "2026-10-01T03:00:00Z",
                             "2026-11-03T01:59:59.900Z", "2026-11-03T02:00:00Z"], ticks=True)
        result = self.normalize(source)
        self.assertEqual(list(result.server_utc_offset_hours), [3, 3, 2, 2])
        self.assertEqual([utc_risk_day(t) for t in result.time_utc],
                         ["2026-09-30", "2026-10-01", "2026-11-02", "2026-11-03"])
        self.assertEqual(list(result.time_msc), list(source.time_msc))
        self.assertEqual(list(result.time_utc_raw), list(source.time_utc))
        self.assertEqual(utc_risk_day(pd.Timestamp("2026-10-01T01:00:00+03:00")), "2026-09-30")

    def test_seasonal_switch_keeps_rates_and_ticks_aligned_across_weekend(self):
        times = ["2026-10-30T23:45:00Z", "2026-11-02T00:00:00Z"]
        rates = self.normalize(raw_epochs(times, ticks=False), kind="rates")
        ticks = self.normalize(raw_epochs(times, ticks=True))
        self.assertEqual(list(rates.time_utc), list(ticks.time_utc))
        self.assertEqual(ticks.time_utc.iloc[1] - ticks.time_utc.iloc[0], pd.Timedelta(hours=49, minutes=15))

    def test_ambiguous_transition_and_outside_year_rejected(self):
        for label in ("2026-03-08T12:00:00Z", "2026-11-01T12:00:00Z", "2027-01-01T10:00:00Z"):
            with self.subTest(label=label), self.assertRaisesRegex(TimeNormalizationError, "ambiguous"):
                self.normalize(raw_epochs([label], ticks=True))

    def test_account_and_symbol_scope_to_apply_case(self):
        frame = raw_epochs(["2026-09-01T12:00:00Z"], ticks=True)
        for symbol, server in (("GBPUSD", replay.SERVER), ("EURUSD", "AnotherDemo")):
            with self.assertRaisesRegex(TimeNormalizationError, "restricted"):
                self.normalize(frame, symbol=symbol, server=server)
        direct = self.normalize(frame, symbol="GBPUSD", clock="verified_utc_epoch")
        self.assertEqual(direct.time_utc.iloc[0], pd.Timestamp(frame.time_utc.iloc[0]))

    def test_rejects_disordered_rederived_or_tampered_epochs(self):
        source = raw_epochs(["2026-09-02T12:00:00Z", "2026-09-01T12:00:00Z"], ticks=True)
        with self.assertRaisesRegex(TimeNormalizationError, "disordered"):
            self.normalize(source)
        valid = source.iloc[1:].copy()
        with self.assertRaisesRegex(TimeNormalizationError, "previous derived"):
            self.normalize(self.normalize(valid))
        with self.assertRaisesRegex(TimeNormalizationError, "milliseconds differ"):
            self.normalize(valid.assign(time_msc=valid.time_msc + 3000))
        with self.assertRaisesRegex(TimeNormalizationError, "disagree"):
            self.normalize(valid.assign(time_utc="2026-09-01T12:00:01Z"))

    def test_local_eurusd_source_samples_match_existing_utc_view(self):
        root = Path(replay.__file__).parent
        raw = root / "historical_eurusd_2026-08-25_2026-11-01"
        previous = root / "experimental_utc_view_eurusd_2026-08-25_2026-11-14"
        for kind, name in (("rates", "EURUSD_M15.csv"), ("ticks", "EURUSD_ticks.csv")):
            original = pd.read_csv(raw / name, nrows=32)
            saved = pd.read_csv(previous / name, nrows=32)
            result = self.normalize(original, kind=kind)
            target = pd.to_datetime(saved.time_utc_estimated, format="mixed", utc=True)
            pd.testing.assert_series_equal(result.time_utc, target, check_names=False)


class StandardReplayTests(unittest.TestCase):
    def quotes(self):
        return pd.DataFrame(dict(time_utc=[T0], bid=[100.00], ask=[100.02]))

    def test_raw_conversion_uses_explicit_asymmetric_legs(self):
        ticks = self.quotes()
        view = executable(ticks)
        self.assertAlmostEqual(view.bid.iloc[0], 99.99)
        self.assertAlmostEqual(view.ask.iloc[0], 100.04)
        self.assertAlmostEqual(view.ask.iloc[0] - view.bid.iloc[0], 0.05)
        self.assertEqual(view.reference_raw_bid.iloc[0], ticks.bid.iloc[0])
        self.assertEqual(view.reference_raw_ask.iloc[0], ticks.ask.iloc[0])
        with self.assertRaisesRegex(ValueError, "already derived"):
            executable(view)

    def test_native_standard_has_no_markup_and_rejects_second_spread_charge(self):
        ticks = self.quotes()
        record = attested(input_quote_basis="standard", spread_model="embedded_in_bid_ask", additional_spread_charge=0)
        pd.testing.assert_series_equal(executable(ticks, record).ask, ticks.ask)
        with self.assertRaisesRegex(ValueError, "exactly once"):
            executable(ticks, dict(record, additional_spread_charge=0.03))
        with self.assertRaisesRegex(ValueError, "cannot receive a markup"):
            executable(ticks, dict(record, markup_total=0.03))

    def test_raw_basis_alone_cannot_define_markup(self):
        for record in (synthetic_prices(allocation_verified=False), synthetic_prices(ask_increment=None)):
            with self.assertRaisesRegex(ValueError, "allocation|explicit"):
                executable(self.quotes(), record)
        with self.assertRaisesRegex(ValueError, "sum"):
            executable(self.quotes(), synthetic_prices(markup_total="0.08"))
        with self.assertRaisesRegex(ValueError, "tick grid"):
            executable(self.quotes(), synthetic_prices(bid_decrement="0.012", ask_increment="0.018"))

    def test_mismatched_profile_different_symbol_or_expired_price_evidence_blocks(self):
        for record, symbol in (
            (synthetic_prices(profile="Raw/USD"), "EURUSD"),
            (synthetic_prices(server="Another-Demo"), "EURUSD"),
            (synthetic_prices(), "USDJPY"),
            (synthetic_prices(effective_to_utc=T0.isoformat()), "EURUSD"),
        ):
            with self.assertRaisesRegex(ValueError, "scope or effective interval"):
                executable(self.quotes(), record, symbol=symbol)

    def test_standard_quotes_drive_execution_and_spread_is_not_charged_twice(self):
        start = T0 - pd.Timedelta(minutes=15)
        times = [start, start + pd.Timedelta(seconds=1), T0, T0 + pd.Timedelta(minutes=15)]
        raw = raw_epochs([at + pd.Timedelta(hours=3) for at in times], ticks=True).assign(
            bid=[100, 100, 100.2, 100.2], ask=[100.02, 100.02, 100.22, 100.22],
        )
        utc = replay_utc_axis(raw, kind="ticks", server=replay.SERVER, symbol="EURUSD", clock="eurusd_case_06494053")
        ticks = replay.standard_price_view(utc, symbol="EURUSD", tick_size=0.01,
                                          evidence=synthetic_prices(), start=start, end=END)
        bars = pd.DataFrame({col: [100, 100.2] for col in ("Open", "High", "Low", "Close")},
                            index=pd.DatetimeIndex([times[0], times[2]]))
        signal = SignalCandidate("EURUSD", "BUY", start - pd.Timedelta(minutes=15), start,
                                 100, 99.9, 100.15, 8, 8, 0, ("mock verified replay",))
        result = run_backtest(
            {"EURUSD": bars}, {"EURUSD": ticks}, {"EURUSD": spec()}, starting_equity=10_000,
            models=models(), candidates=[signal], required_symbols=("EURUSD",),
            bar_price_source_by_symbol={"EURUSD": "RAW_BID"},
            config=BacktestConfig(risk_sizing_mode="adverse_execution_budget", strict_execution_risk=True,
                                  max_spread={"EURUSD": 0.10}),
            snapshot_times_utc=(T0 + pd.Timedelta(seconds=1),),
        )
        row = result.trades[0]
        self.assertAlmostEqual(row["entry_price"], 100.04)
        self.assertAlmostEqual(row["exit_price"], 100.19)
        self.assertAlmostEqual(row["volume"], 0.16)
        self.assertAlmostEqual(row["net_profit"], (0.15 * 1000 - 8) * 0.16)
        self.assertAlmostEqual(row["reserved_stop_risk_money"], (140 + 6 + 5) * 0.16)
        ledger = result.state_snapshots[0]["risk_state"]
        self.assertAlmostEqual(ledger["daily_entry_costs_by_utc_date"]["2026-08-31"], -3 * 0.16)
        self.assertAlmostEqual(ledger["daily_closed_pnl_by_utc_date"]["2026-09-01"], (150 - 5) * 0.16)

    def test_batch_with_current_evidence_never_dispatches(self):
        with tempfile.TemporaryDirectory() as out, patch.object(replay, "run_backtest") as run:
            jobs = {symbol: replay.ReplayJob(Path("bars"), Path("ticks"), spec(symbol), models(),
                                            "mock", 1000, T0.isoformat(), END.isoformat())
                    for symbol in replay.SCOPE}
            report = replay.run_verified_batch(jobs, Path(out) / "blocked")
        run.assert_not_called()
        self.assertEqual(set(report), set(replay.SCOPE))
        self.assertTrue(all(row["status"] == "blocked" for row in report.values()))

    def test_preflight_requires_synchronization_explicit_fees_and_matching_hash(self):
        with tempfile.TemporaryDirectory() as out:
            root = Path(out)
            bars, ticks = root / "bars.csv", root / "ticks.csv"
            axes = raw_epochs([T0 + pd.Timedelta(hours=3)], ticks=False)
            axes.assign(Open=100, High=100, Low=100, Close=100).to_csv(bars, index=False)
            raw_epochs([T0 + pd.Timedelta(hours=3)], ticks=True).assign(bid=100, ask=100.02).to_csv(ticks, index=False)
            job = replay.ReplayJob(bars, ticks, spec(), models(), "mock", 1000, T0.isoformat(), END.isoformat())
            record = {
                "timeline": attested(clock_for_rates="eurusd_case_06494053", clock_for_ticks="eurusd_case_06494053"),
                "completion": attested(synchronization_evidence="mock repeated history", gap_and_duplicate_review="mock",
                                       bars_sha256=hashlib.sha256(bars.read_bytes()).hexdigest(),
                                       ticks_sha256=hashlib.sha256(ticks.read_bytes()).hexdigest()),
                "prices": synthetic_prices(strategy_bar_reference="RAW_BID", strategy_bar_reference_source="mock"),
                "execution_costs": attested(currency="USD", model_id="mock", profit_source="mock", margin_source="mock",
                    swap_source="mock", carry_reserve_source="mock", commission_per_lot_side=2,
                    fee_per_lot_side=1, slippage_points=0, entry_slippage_budget_points=3, stop_slippage_budget_points=4),
            }
            def prepare(candidate=job):
                return replay._prepare_job("EURUSD", candidate, record, server=replay.SERVER, profile=replay.PROFILE)
            _, corrected, cfg, reference = prepare()
            self.assertEqual(corrected.time_utc.iloc[0], T0)
            self.assertTrue(cfg.strict_execution_risk)
            self.assertEqual(reference, "RAW_BID")
            with self.assertRaisesRegex(ValueError, "Carry reserve"):
                prepare(replace(job, models=replace(job.models, carry_reserve_per_lot=None)))
            evidence = replay.load_evidence()
            evidence["symbols"]["EURUSD"] = record
            path = root / "evidence.json"
            path.write_text(json.dumps(evidence), encoding="utf-8")
            with patch.object(replay, "run_backtest") as run, patch.object(replay, "export_result") as export:
                def export_into_folder(result, output):
                    output.mkdir()
                    return output
                export.side_effect = export_into_folder
                outcome = replay.run_verified_batch({"EURUSD": job}, root / "approved", evidence_path=path)
                self.assertEqual(outcome["EURUSD"]["status"], "finished")
                self.assertEqual(run.call_args.kwargs["required_symbols"], ("EURUSD",))
            fee = record["execution_costs"].pop("fee_per_lot_side")
            with self.assertRaisesRegex(ValueError, "fee_per_lot_side"):
                prepare()
            record["execution_costs"]["fee_per_lot_side"] = fee
            synced = record["completion"].pop("synchronization_evidence")
            with self.assertRaisesRegex(ValueError, "synchronization"):
                prepare()
            record["completion"]["synchronization_evidence"] = synced
            ticks.write_text("different data", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "checksum"):
                prepare()
