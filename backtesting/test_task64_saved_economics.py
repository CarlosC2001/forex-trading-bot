"""Offline checks of the actual Task 63 snapshot and 12-hour reserve scenarios."""

import json
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP
from pathlib import Path
from unittest.mock import Mock

from conservative_risk import count_scheduled_rollovers, swap_reserve_details, value_swap_in_account_currency


RUN = (
    Path(__file__).parent / "diagnostics/tarea63_runs"
    / "20261120T015341Z_1669ed78e4e942a884dc2eabb0fccc05"
)
CENT = Decimal("0.01")
CALENDAR_SCENARIO = {
    "timezone_name": "America/New_York",
    "rollover_hour": 17,
    "rollover_minute": 0,
    "weekdays": (0, 1, 2, 3, 4),
    "triple_weekday": 2,
}


def decimal(number):
    return Decimal(str(number))


class SavedEconomicsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = {path.name: path.read_bytes() for path in RUN.iterdir() if path.is_file()}
        cls.snapshots = {symbol: json.loads(cls.files[f"{symbol}.json"]) for symbol in ("GBPUSD", "USDJPY")}

    @classmethod
    def tearDownClass(cls):
        for name, content in cls.files.items():
            if (RUN / name).read_bytes() != content:
                raise AssertionError(f"Saved artifact changed: {name}")

    def test_saved_read_only_run_is_complete_and_quote_spreads_match(self):
        self.assertEqual(set(self.files), {"GBPUSD.json", "USDJPY.json", "summary.json", "initialize.jsonl",
                                           "stdout.txt", "stderr.txt"})
        summary = json.loads(self.files["summary.json"])
        stages = [json.loads(line) for line in self.files["initialize.jsonl"].splitlines()]
        self.assertEqual(summary["status"], "finished")
        self.assertEqual(summary["account"]["currency"], "USD")
        self.assertEqual(summary["account"]["equity"], 1000)
        self.assertEqual(summary["account"]["margin"], 0)
        self.assertEqual(stages[-1]["stage"], "shutdown_finished")
        for key in ("orders_sent", "telegram_sent", "authorizes_order"):
            self.assertIs(summary[key], False)
        self.assertFalse(self.files["stdout.txt"] or self.files["stderr.txt"])
        for symbol, points in (("GBPUSD", 10), ("USDJPY", 9)):
            with self.subTest(symbol=symbol):
                saved = self.snapshots[symbol]
                self.assertEqual(saved["status"], summary["symbols"][symbol])
                self.assertIs(saved["authorizes_order"], False)
                quote = saved["quote"]
                raw = quote["original"]
                delta = decimal(raw["ask"]) - decimal(raw["bid"])
                self.assertEqual(delta / decimal(saved["specification"]["point"]), points)
                self.assertEqual(delta, decimal(quote["spread_price"]))
                self.assertEqual(quote["offset_candidate_hours"], 2)
                self.assertTrue(0 < -quote["tick_minus_observation_seconds_by_offset"]["2"] < 0.20)

    def test_gbpusd_contract_reproduces_saved_cash_values(self):
        snapshot = self.snapshots["GBPUSD"]
        spec = snapshot["specification"]
        value_per_point_lot = decimal(spec["trade_contract_size"]) * decimal(spec["point"])
        self.assertEqual(value_per_point_lot, Decimal(1))
        for side in ("BUY", "SELL"):
            with self.subTest(side=side):
                row = snapshot["calculations"][side]
                volume = decimal(row["minimum_lot"])
                signed = (decimal(row["swap_rate_raw"]) * value_per_point_lot).quantize(CENT, ROUND_HALF_UP)
                self.assertEqual(signed, decimal(row["signed_swap_per_lot_usd"]))
                self.assertEqual((abs(signed) * volume * 3).quantize(Decimal("0.0001")),
                                 decimal(row["three_units_at_minimum_usd"]).quantize(Decimal("0.0001")))
                move = abs(decimal(row["reference_price"]) - decimal(row["hypothetical_100_tick_price"]))
                self.assertEqual(move * decimal(spec["trade_contract_size"]) * volume,
                                 decimal(row["hypothetical_100_tick_loss_usd"]))
                margin = decimal(spec["trade_contract_size"]) * volume * decimal(row["reference_price"]) / 100
                self.assertEqual(margin.quantize(CENT, ROUND_HALF_UP), decimal(row["margin_usd"]))
                self.assertIsNone(row["margin_error"])
                self.assertIsNone(row["profit_error"])

    def test_usdjpy_quote_and_tick_values_support_already_converted_cash(self):
        saved = self.snapshots["USDJPY"]
        spec = saved["specification"]
        self.assertEqual(spec["currency_profit"], "JPY")
        self.assertEqual(spec["currency_margin"], "USD")
        jpy_per_point_lot = decimal(spec["point"]) * decimal(spec["trade_contract_size"])
        self.assertEqual(jpy_per_point_lot, 100)
        for side, quote_side, sign, point_value, signed_account_cash in (
            ("BUY", "ask", 1, "trade_tick_value_profit", Decimal("5.31")),
            ("SELL", "bid", -1, "trade_tick_value_loss", Decimal("-10.85")),
        ):
            with self.subTest(side=side):
                row = saved["calculations"][side]
                jpy = decimal(row["swap_rate_raw"]) * jpy_per_point_lot
                reference = decimal(saved["quote"]["original"][quote_side])
                self.assertLess(abs(jpy / reference - signed_account_cash), CENT)
                self.assertLess(abs(decimal(row["swap_rate_raw"]) * decimal(spec[point_value])
                                    - signed_account_cash), CENT)
                shifted = reference + sign * decimal(row["swap_rate_raw"]) * decimal(spec["point"])
                self.assertEqual((jpy / shifted).quantize(CENT, ROUND_HALF_UP), signed_account_cash)
                self.assertEqual(decimal(row["signed_swap_per_lot_usd"]), signed_account_cash)
                self.assertEqual(decimal(row["hypothetical_100_tick_loss_usd"]), Decimal("0.63"))
                self.assertEqual(decimal(row["margin_usd"]), Decimal("10.00"))

    def test_broker_cash_mock_does_not_apply_second_currency_conversion(self):
        for symbol, snapshot in self.snapshots.items():
            for direction, row in snapshot["calculations"].items():
                with self.subTest(symbol=symbol, direction=direction):
                    api = Mock(ORDER_TYPE_BUY=0, ORDER_TYPE_SELL=1)
                    api.order_calc_profit.return_value = row["signed_swap_per_lot_usd"]
                    point = snapshot["specification"]["point"]
                    signed = value_swap_in_account_currency(
                        api, symbol=symbol, direction=direction, raw_value=row["swap_rate_raw"],
                        swap_mode="points", account_currency="USD", reference_price=row["reference_price"],
                        point=point,
                    )
                    self.assertEqual(signed, row["signed_swap_per_lot_usd"])
                    action, called_symbol, volume, price, shifted = api.order_calc_profit.call_args.args
                    self.assertEqual((action, called_symbol, volume), (0 if direction == "BUY" else 1, symbol, 1.0))
                    move = row["swap_rate_raw"] * point * (1 if direction == "BUY" else -1)
                    self.assertAlmostEqual(shifted - price, move)
                    api.order_send.assert_not_called()

    def test_conditional_reserve_rounds_up_and_one_cent_less_is_rejected(self):
        rows = self.snapshots["GBPUSD"]["calculations"]
        costs = {
            "currency": "USD", "swap_currency": "USD",
            "swap_reserve_as_of_utc": datetime.now(timezone.utc).isoformat(),
            "swap_reserve_source": "Archived demo snapshot used as a test fixture",
            "swap_horizon_hours": 12, "swap_rollovers_covered": 1, "swap_rollover_units_covered": 3,
            "swap_triple_rollover_included": True,
            "swap_worst_case_debit_per_rollover_by_direction": {
                side: -row["signed_swap_per_lot_usd"] for side, row in rows.items()
            },
            "swap_rollover_hour": CALENDAR_SCENARIO["rollover_hour"],
            "swap_rollover_minute": CALENDAR_SCENARIO["rollover_minute"],
            "swap_rollover_weekdays": CALENDAR_SCENARIO["weekdays"],
            "swap_rollover_timezone": CALENDAR_SCENARIO["timezone_name"],
            "swap_triple_rollover_weekday": CALENDAR_SCENARIO["triple_weekday"],
        }
        for side, expected in (("BUY", Decimal("0.12")), ("SELL", Decimal("0.13"))):
            with self.subTest(side=side):
                volume = decimal(rows[side]["minimum_lot"])
                reserve = decimal(rows[side]["three_units_at_minimum_usd"]).quantize(CENT, ROUND_CEILING)
                self.assertEqual(reserve, expected)
                costs["swap_reserve_by_direction"] = {side: float(reserve / volume)}
                self.assertEqual(decimal(swap_reserve_details(costs, "USD", side)["reserve_per_lot"]) * volume,
                                 expected)
                costs["swap_reserve_by_direction"] = {side: float((reserve - CENT) / volume)}
                with self.assertRaisesRegex(ValueError, "swap_reserve_amount_below_declared_rollover_cost"):
                    swap_reserve_details(costs, "USD", side)

    def test_official_ordinary_cutoff_scenario_respects_dst_and_window_boundaries(self):
        for fill, units in (
            ("2026-11-18T09:59:59+00:00", 0),
            ("2026-11-18T10:00:00+00:00", 3),
            ("2026-11-18T22:00:00+00:00", 0),
            ("2026-07-08T09:00:00+00:00", 3),
        ):
            with self.subTest(fill=fill):
                start = datetime.fromisoformat(fill)
                result = count_scheduled_rollovers(start, start + timedelta(hours=12), **CALENDAR_SCENARIO)
                self.assertEqual(result["weighted_units"], units)
