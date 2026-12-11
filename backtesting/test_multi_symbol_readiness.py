import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from backtesting import multi_symbol_readiness as research
from backtesting.diagnostics import tarea54_readonly as probe
from conservative_risk import (
    RiskSizingDecision, count_scheduled_rollovers, reconcile_order_fill, swap_debit_only,
    value_swap_in_account_currency,
)


UTC = timezone.utc
SPECS = {
    # Mock values cover different price units and currency conversion.
    "GBPUSD": (1.30, 1.3001, 0.00001, 5, 100_000, "GBP", "USD", "GBP"),
    "USDJPY": (150.0, 150.009, 0.001, 3, 100_000, "USD", "JPY", "USD"),
    "XAUUSD": (2500.00, 2500.18, 0.01, 2, 100, "XAU", "USD", "XAU"),
    "BTCUSD": (80000.00, 80005.00, 0.01, 2, 1, "USD", "USD", "USD"),
}


def symbol_spec(symbol):
    _, _, point, digits, contract, base, profit, margin = SPECS[symbol]
    return NS(name=symbol, point=point, trade_tick_size=point, digits=digits, trade_contract_size=contract,
              currency_base=base, currency_profit=profit, currency_margin=margin, trade_mode=4,
              volume_min=0.01, volume_max=10.0, volume_step=0.01, trade_stops_level=3, trade_freeze_level=0)


def api_mock():
    api = Mock()
    api.symbol_info.side_effect = symbol_spec
    api.ORDER_TYPE_BUY, api.ORDER_TYPE_SELL, api.COPY_TICKS_ALL = 0, 1, 3
    api.ACCOUNT_TRADE_MODE_DEMO = 0
    api.SYMBOL_TRADE_MODE_FULL = 4
    api.account_info.return_value = NS(
        equity=1000.0, margin_free=1000.0, login=1, server=research.SERVER, currency="USD", trade_mode=0,
    )
    api.terminal_info.return_value = NS(connected=True, build=123)
    api.positions_get.return_value = ()
    api.orders_get.return_value = ()

    def profit(action, symbol, volume, entry, stop):
        spec = symbol_spec(symbol)
        conversion = stop if spec.currency_profit == "JPY" else 1.0
        return (stop - entry) * (1 if action == 0 else -1) * volume * spec.trade_contract_size / conversion

    api.order_calc_profit.side_effect = profit
    api.order_calc_margin.side_effect = lambda _, symbol, volume, price: (
        volume * symbol_spec(symbol).trade_contract_size * (1.0 if symbol == "USDJPY" else price) / 100
    )
    return api


def settings():
    return NS(TRADING_MODE="signals", ALLOW_REAL_TRADING=False, ENABLE_CONSERVATIVE_RISK=False,
              EXPECTED_SERVER=research.SERVER, EXPECTED_ACCOUNT_LOGIN=1, ACCOUNT_STATE_NAMESPACE="new",
              account_state_namespace=lambda server, login: "new" if login == 1 and server == research.SERVER else "old")


def verified(now, **fields):
    return {"verified": True, "source": "mock evidence", "as_of_utc": (now - timedelta(seconds=1)).isoformat(),
            "valid_until_utc": (now + timedelta(hours=1)).isoformat(), **fields}


def live_policy(now):
    return {
        "bid_ask": verified(now, spread_model="embedded_in_executable_bid_ask"),
        "cash_valuation": verified(now, method="mt5_account_currency"),
        "execution_costs": verified(now, currency="USD", commission_entry_per_lot=1, commission_exit_per_lot=1,
                                    fee_entry_per_lot=0.15, fee_exit_per_lot=0.15),
        "slippage": verified(now, entry_points=3, stop_points=4),
        "swap": verified(now, swap_currency="USD", swap_horizon_hours=24,
                         swap_reserve_by_direction={"BUY": 4, "SELL": 8},
                         swap_worst_case_debit_per_rollover_by_direction={"BUY": 1, "SELL": 2},
                         swap_rollovers_covered=2, swap_rollover_units_covered=4,
                         swap_triple_rollover_included=True, swap_rollover_timezone="UTC",
                         swap_rollover_hour=22, swap_rollover_minute=0,
                         swap_rollover_weekdays=(0, 1, 2, 3, 4), swap_triple_rollover_weekday=2),
    }


def tick(epoch, bid, ask, flags=6):
    msc = round(epoch * 1000)
    return {"time": msc // 1000, "time_msc": msc, "bid": bid, "ask": ask, "flags": flags}


class MultiSymbolResearchTests(unittest.TestCase):
    def setUp(self):
        self.registry = research.load_registry()
        self.now = datetime.now(UTC)
        self.api = api_mock()

    def size(self, symbol, side="BUY", *, remaining=10.0, stop_distance=None):
        spec = symbol_spec(symbol)
        bid, ask, *_ = SPECS[symbol]
        distance = stop_distance or (50 if symbol == "BTCUSD" else 40 * spec.point)
        return research.preview_sizing(
            self.registry, self.api, symbol=symbol, direction=side, bid=bid, ask=ask, now=self.now,
            stop_loss=bid - distance if side == "BUY" else ask + distance,
            equity=1000.0, margin_free_money=1000.0, aggregate_risk_remaining_money=remaining,
        )

    def test_each_symbol_uses_executable_side_and_native_profit_and_margin(self):
        for symbol in research.SYMBOLS:
            self.registry[symbol]["live"] = live_policy(self.now)
            for side in ("BUY", "SELL"):
                with self.subTest(symbol=symbol, side=side):
                    result = self.size(symbol, side)
                    self.assertTrue(result.accepted, result)
                    self.assertEqual(result.risk_budget_money, 2.5)
                    self.assertLessEqual(result.adverse_risk_money, 2.5)
                    self.assertEqual(result.currency_profit, symbol_spec(symbol).currency_profit)
                    self.assertEqual(result.contract_size, symbol_spec(symbol).trade_contract_size)
                    bid, ask, *_ = SPECS[symbol]
                    self.assertEqual(result.quote_price, ask if side == "BUY" else bid)
                    self.assertAlmostEqual(result.spread_price, ask - bid)
                    sign = 1 if side == "BUY" else -1
                    self.assertGreater(sign * (result.adverse_entry_price - result.quote_price), 0)
                    self.assertGreater(sign * (result.stop_loss_price - result.adverse_stop_price), 0)
                    loss = self.api.order_calc_profit.side_effect(
                        0 if side == "BUY" else 1, symbol, result.volume,
                        result.adverse_entry_price, result.adverse_stop_price,
                    )
                    self.assertAlmostEqual(result.adverse_risk_money, -loss + result.volume * result.costs_per_lot)
                    self.assertAlmostEqual(result.costs_per_lot, 6.3 if side == "BUY" else 10.3)
                    self.assertAlmostEqual(result.volume / result.volume_step, round(result.volume / result.volume_step))
                    self.assertGreater(result.margin_required_money, 0)
        self.api.order_send.assert_not_called()

    def test_minimum_lot_aggregate_and_margin_rejections(self):
        for symbol in research.SYMBOLS:
            self.registry[symbol]["live"] = live_policy(self.now)
        self.assertEqual(self.size("BTCUSD", stop_distance=300).reason, "minimum_volume_exceeds_risk_budget")
        self.assertEqual(self.size("XAUUSD", remaining=0.0).reason, "aggregate_risk_exhausted")
        self.assertEqual(self.size("GBPUSD", remaining=0.01).reason, "minimum_volume_exceeds_risk_budget")
        self.api.account_info.return_value.margin_free = 0.01
        self.assertEqual(self.size("USDJPY").reason, "insufficient_free_margin")

    def test_preview_rejects_even_within_production_rounding_tolerance(self):
        self.registry["GBPUSD"]["live"] = live_policy(self.now)
        candidate = RiskSizingDecision(
            True, volume=0.01, risk_budget_money=2.50, adverse_risk_money=2.504,
            margin_required_money=10.0, margin_free_money=100.0,
        )
        with patch.object(research, "size_order_conservatively", return_value=candidate):
            result = self.size("GBPUSD")
        self.assertFalse(result.accepted)
        self.assertEqual(result.reason, "adverse_risk_above_strict_budget")

    def test_post_fill_revaluation_and_unconfirmed_protection_per_symbol(self):
        self.api.TRADE_RETCODE_DONE = 10009
        self.api.POSITION_TYPE_BUY = 0
        self.api.ACCOUNT_MARGIN_MODE_RETAIL_NETTING = 0
        self.api.account_info.return_value.margin_mode = 0
        for symbol in research.SYMBOLS:
            with self.subTest(symbol=symbol):
                self.registry[symbol]["live"] = live_policy(self.now)
                bid, ask, point, *_ = SPECS[symbol]
                distance = 50 if symbol == "BTCUSD" else 40 * point
                sl, tp = bid - distance, ask + 30 * (ask - bid + distance)
                pos = NS(ticket=100, identifier=100, magic=321, type=0, price_open=ask,
                         sl=sl, tp=tp, volume=0.01)
                self.api.positions_get.return_value = (pos,)
                settings = research.live_sizing_inputs(self.registry, symbol, "USD", "BUY", now=self.now)
                options = dict(
                    symbol=symbol, direction="BUY", order_result=NS(retcode=10009, order=100, volume=0.01),
                    requested_volume=0.01, requested_sl=sl, requested_tp=tp, risk_budget_money=2.5,
                    aggregate_risk_remaining_money=10, stop_slippage_points=settings["stop_slippage_points"],
                    costs=settings["costs"], bot_magic=321,
                )
                self.assertEqual(reconcile_order_fill(self.api, **options).status, "within_budget")
                pos.price_open = ask + 10 * (ask - sl)
                over = reconcile_order_fill(self.api, **options)
                self.assertTrue(over.block_new_entries)
                self.assertGreater(over.risk_excess_money, 0)
                pos.tp = 0
                self.assertEqual(reconcile_order_fill(self.api, **options).status, "protection_unconfirmed")
        self.api.order_send.assert_not_called()

    def test_live_unknown_or_expired_costs_block_with_no_symbol_fallback(self):
        self.registry["GBPUSD"]["live"] = live_policy(self.now)
        with self.assertRaisesRegex(ValueError, "execution_costs"):
            self.size("USDJPY")
        self.registry["GBPUSD"]["live"]["execution_costs"].pop("fee_exit_per_lot")
        with self.assertRaisesRegex(ValueError, "fee"):
            self.size("GBPUSD")
        self.registry["GBPUSD"]["live"] = live_policy(self.now)
        self.registry["GBPUSD"]["live"]["slippage"]["valid_until_utc"] = self.now.isoformat()
        with self.assertRaisesRegex(ValueError, "expired"):
            research.live_sizing_inputs(self.registry, "GBPUSD", "USD", "SELL", now=self.now + timedelta(seconds=1))
        with self.assertRaisesRegex(ValueError, "outside"):
            research.live_sizing_inputs(self.registry, "EURUSD", "USD", "SELL", now=self.now)

    def test_unknown_swap_horizon_or_insufficient_triple_reserve_blocks(self):
        self.registry["XAUUSD"]["live"] = live_policy(self.now)
        swap = self.registry["XAUUSD"]["live"]["swap"]
        swap["swap_horizon_hours"] = None
        with self.assertRaisesRegex(ValueError, "swap_reserve"):
            self.size("XAUUSD")
        swap.update(swap_horizon_hours=24, swap_rollover_units_covered=3)
        with self.assertRaisesRegex(ValueError, "triple"):
            self.size("XAUUSD")

    def test_monetary_carry_uses_mt5_conversion_and_no_credit(self):
        for side in ("BUY", "SELL"):
            value = value_swap_in_account_currency(
                self.api, symbol="USDJPY", direction=side, raw_value=-10, swap_mode="points",
                account_currency="USD", reference_price=150, point=0.001,
            )
            self.assertAlmostEqual(value, -1000 / (149.99 if side == "BUY" else 150.01))
        self.assertEqual(swap_debit_only(3), 0)
        for triple in (2, 4):
            result = count_scheduled_rollovers(
                datetime(2026, 11, 16, tzinfo=UTC), datetime(2026, 11, 21, tzinfo=UTC),
                timezone_name="UTC", rollover_hour=22, rollover_minute=0, weekdays=(0, 1, 2, 3, 4),
                triple_weekday=triple,
            )
            self.assertEqual((result["event_count"], result["weighted_units"]), (5, 7))
            self.assertEqual(result["events"][triple]["weight"], 3)

    def test_historical_gate_requires_attested_basis_and_integrity(self):
        now = self.now
        with self.assertRaisesRegex(ValueError, "timeline"):
            research.historical_inputs(self.registry, "GBPUSD")
        self.registry["GBPUSD"]["historical"] = dict(
            folder="sample", timeline=verified(now), coverage=verified(now), execution_models=verified(now),
            price_basis=verified(now, spread_model="embedded_in_executable_bid_ask"), bar_price_source="BID",
        )
        entry = self.registry["GBPUSD"]["historical"]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "sample").mkdir()
            for name, field in (("M15", "bars"), ("ticks", "ticks")):
                path = root / "sample" / f"GBPUSD_{name}.csv"
                path.write_bytes(name.encode())
                entry[f"{field}_sha256"] = hashlib.sha256(name.encode()).hexdigest()
            _, ticks, basis = research.historical_inputs(self.registry, "GBPUSD", root=root)
            self.assertEqual(basis, "BID")
            ticks.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "ticks_sha256"):
                research.historical_inputs(self.registry, "GBPUSD", root=root)

    def test_batch_does_not_dispatch_unverified_replays(self):
        jobs = {s: (NS(symbol=s), object(), 1000) for s in research.SYMBOLS}
        with tempfile.TemporaryDirectory() as folder, patch("backtesting.engine.run_backtest") as run:
            output = Path(folder) / "run"
            result = research.run_ready_backtests(self.registry, jobs, output)
            run.assert_not_called()
            self.assertEqual(set(result), set(research.SYMBOLS))
            self.assertTrue(all(row["status"] == "blocked" for row in result.values()))
            self.assertTrue((output / "summary.json").is_file())


class ReadonlyProbeTests(unittest.TestCase):
    def setUp(self):
        self.api = api_mock()
        self.cfg = settings()
        self.epoch = datetime(2026, 11, 18, 17, tzinfo=UTC).timestamp()
        self.ntp = {"source": "mock NTP", "system_minus_independent_seconds": 0.0, "round_trip_seconds": 0.1,
                    "estimated_utc_at_receipt": probe._iso(self.epoch),
                    "estimated_epoch_at_receipt": self.epoch, "mono_at_receipt": 0.0}

    def test_live_offset_candidates_require_recent_ticks_per_symbol(self):
        for offset in (0, 2, 3):
            sample = probe.observed_tick(tick(self.epoch + 3600 * offset, 150.0, 150.010), self.epoch, self.epoch)
            self.assertEqual(sample["offset_candidate_hours"], offset)
        stale = probe.observed_tick(tick(self.epoch + 7200 - 15, 150.0, 150.010), self.epoch, self.epoch)
        self.assertIsNone(stale["offset_candidate_hours"])

    def test_capture_requires_advancing_ticks_and_rejects_reversal(self):
        raw = tick(self.epoch + 7200, 1.30, 1.3001)
        self.api.symbol_info_tick.return_value = raw
        clock = iter(range(20))
        capture = dict(mono=lambda: next(clock), wall=lambda: self.epoch, sleep=lambda _: None)
        self.assertEqual(probe.capture_ticks(self.api, "GBPUSD", self.ntp, **capture)[1],
                         "insufficient_advancing_quotes")
        self.api.symbol_info_tick.side_effect = [raw, tick(self.epoch + 7199, 1.30, 1.3001)]
        clock = iter(range(20))
        self.assertEqual(probe.capture_ticks(self.api, "GBPUSD", self.ntp, **capture)[1], "tick_time_reversed")

    def test_raw_pair_comparison_detects_markup_and_ambiguous_milliseconds(self):
        live = probe.observed_tick(tick(self.epoch + 7200, 1.30000, 1.30009), self.epoch, self.epoch)
        historical = tick(self.epoch + 7200, 1.30004, 1.30005)
        result = probe.price_matches([live], [historical], 0.00001)[0]
        self.assertEqual((result["bid_delta_points"], result["ask_delta_points"],
                          result["spread_delta_points"], result["midpoint_delta_points"]), (4, -4, -8, 0))
        self.assertEqual(probe.price_matches([live], [historical, historical], 0.00001)[0]["same_epoch_count"], 2)
        self.assertEqual(probe.price_matches([live], [dict(historical, time_msc=1)], 0.00001), [])

    def test_window_caps_and_empty_or_failed_responses(self):
        center = datetime.fromtimestamp(self.epoch, UTC)
        self.api.copy_ticks_range.return_value = [None] * (probe.MAX_ROWS_PER_WINDOW + 1)
        self.assertEqual(probe.query_window(self.api, "BTCUSD", [center], [], 0.01)["status"], "row_cap_exceeded")
        self.api.last_error.return_value = (-4, "message excluded")
        self.api.copy_ticks_range.return_value = None
        self.assertEqual(probe.query_window(self.api, "XAUUSD", [center], [], 0.01)["error_code"], -4)
        self.api.copy_ticks_range.return_value = []
        self.assertTrue(probe.query_window(self.api, "XAUUSD", [center], [], 0.01)["empty_error_code_may_be_stale"])
        for call in self.api.copy_ticks_range.call_args_list:
            self.assertEqual(call.args[2] - call.args[1], timedelta(seconds=2))
            self.assertEqual(call.args[1].tzinfo, UTC)

    def test_batch_visits_four_symbols_and_isolates_read_failures(self):
        def symbol_info(symbol):
            if symbol == "XAUUSD":
                return None
            return symbol_spec(symbol)

        def samples(api, symbol, ntp):
            bid, ask, *_ = SPECS[symbol]
            return [probe.observed_tick(tick(self.epoch + i + 7200, bid, ask),
                                        self.epoch + i, self.epoch + i) for i in range(2)], "observed_consistent_offset"

        self.api.symbol_info.side_effect = symbol_info
        self.api.last_error.return_value = (-1, "message excluded")

        def history(symbol, start, end, flags):
            if symbol == "GBPUSD":
                raise RuntimeError("symbol failed")
            bid, ask, *_ = SPECS[symbol]
            return [tick(self.epoch + i + 7200, bid, ask) for i in range(2)] if start.hour == 18 else []

        self.api.copy_ticks_range.side_effect = history
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(probe, "capture_ticks", side_effect=samples),
            patch.object(probe.time, "sleep"),
        ):
            output = Path(folder)
            self.assertEqual(probe.collect_batch(self.api, self.cfg, output, ntp_query=lambda: self.ntp), 0)
            result = json.loads((output / "summary.json").read_text("utf-8"))
            self.assertEqual(result["symbols"]["XAUUSD"], "symbol_unavailable")
            self.assertEqual(result["symbols"]["GBPUSD"], "historical_correspondence_unresolved")
            self.assertEqual(result["symbols"]["BTCUSD"], "evidence_captured")
            self.assertEqual(result["symbols"]["USDJPY"], "evidence_captured")
            self.assertNotIn("login", (output / "BTCUSD.json").read_text("utf-8"))
        for name in ("order_send", "order_check", "symbol_select", "login"):
            getattr(self.api, name).assert_not_called()

    def test_wrong_account_or_disconnect_blocks_and_recheck_recovers_identity(self):
        self.api.account_info.return_value.login = 9
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder)
            self.assertEqual(probe.collect_batch(self.api, self.cfg, output, ntp_query=lambda: self.ntp), 2)
            self.api.symbol_info.assert_not_called()
        self.api.account_info.return_value.login = 1
        self.api.terminal_info.return_value.connected = False
        with self.assertRaises(probe.IdentityBlocked):
            probe.guarded_account(self.api, self.cfg)
        self.api.terminal_info.return_value.connected = True
        probe.guarded_account(self.api, self.cfg)
        self.api.initialize.assert_not_called()
        self.api.login.assert_not_called()

    def test_bad_independent_reference_does_not_probe_symbols(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(probe.collect_batch(
                self.api, self.cfg, Path(folder), ntp_query=lambda: dict(self.ntp, round_trip_seconds=5)
            ), 2)
        self.api.symbol_info.assert_not_called()


class ExistingOrderGuardTests(unittest.TestCase):
    def test_signals_does_not_access_order_api_for_any_symbol(self):
        import order_manager as orders

        with (
            patch.object(orders, "get_pending_orders", return_value={}),
            patch.object(orders, "TRADING_MODE", "signals"),
            patch.object(orders, "ENABLE_CONSERVATIVE_RISK", False),
            patch.object(orders, "mt5", new=Mock()) as api,
        ):
            for symbol in research.SYMBOLS:
                self.assertEqual(orders.send_order(symbol, "BUY", 1.0, 2.0).status, "rejected")
            api.order_send.assert_not_called()
            api.order_check.assert_not_called()

    def test_one_claim_blocks_other_symbols_after_restart_without_touching_old_account(self):
        import order_manager as orders

        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]) as folder:
            old = Path(folder) / "old_trial.json.claimed"
            old.write_bytes(b"old account marker")
            state = str(Path(folder) / "new_trial.json")
            with patch.object(orders, "DEMO_TEST_STATE_FILE", state):
                self.assertFalse(orders.demo_test_entry_locked())
                orders._claim_demo_test_entry("GBPUSD", "BUY", {"symbol": "GBPUSD"})
            script = (
                "import sys, order_manager as o; from unittest.mock import Mock; "
                "o.DEMO_TEST_STATE_FILE = sys.argv[1]; o.TRADING_MODE = 'demo'; "
                "o.conservative_risk_locked = lambda: False; o.mt5 = Mock(); "
                "assert o.send_order('BTCUSD','SELL',2,1).status == 'blocked'; "
                "o.mt5.order_send.assert_not_called()"
            )
            subprocess.run([sys.executable, "-B", "-c", script, state], check=True, timeout=30)
            self.assertEqual(old.read_bytes(), b"old account marker")
