"""Pruebas offline de check_swap de multi_demo.py: no importa config ni MetaTrader5.

Extrae por AST la funcion del archivo real para evaluar solo el calculo.
No crea archivos, no consulta terminal ni ejecuta operaciones.
"""
import ast
import math
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
NOW = datetime(2026, 11, 25, 15, 34, tzinfo=timezone.utc)


def load_check_swap(path):
    tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
    defs = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "check_swap"]
    if len(defs) != 1:
        raise RuntimeError("check_swap no encontrada exactamente una vez")
    scope = {
        "math": math,
        "timedelta": timedelta,
        "calendar_utc": lambda value: datetime.fromisoformat(value) if isinstance(value, str) else value,
        "swap_debit_only": lambda n: max(0.0, -n),
    }
    scope["calls"] = []

    def points_converter(api, **kwargs):
        scope["calls"].append(kwargs)
        return kwargs["raw_value"] * 2.0

    scope["value_swap_in_account_currency"] = points_converter
    exec(compile(ast.Module(body=defs, type_ignores=[]), str(path), "exec"), scope)
    return scope["check_swap"], scope["calls"]


API = SimpleNamespace(SYMBOL_SWAP_MODE_POINTS=1)


class SwapBTCMode5Tests(unittest.TestCase):
    def setUp(self):
        self.fn, self.calls = load_check_swap(HERE / "multi_demo.py")
        self.info = SimpleNamespace(
            name="BTCUSD", swap_mode=5, swap_long=-20.0, swap_short=0.0,
            swap_rollover3days=7, currency_profit="USD", trade_contract_size=1.0,
            volume_min=0.01, point=0.01,
        )
        self.tick = SimpleNamespace(ask=58229.53, bid=58224.53)
        self.snap = {
            "source": "mock:broker_contract_verified", "as_of_utc": (NOW - timedelta(hours=1)).isoformat(),
            "valid_until_utc": (NOW + timedelta(hours=4)).isoformat(),
            "mode": 5, "triple_day": 7, "BUY": -20.0, "SELL": 0.0,
            "currency_profit": "USD", "contract_size": 1.0,
            "swap_amount_unit": "USD_per_lot_per_rollover",
        }
        self.costs = {"swap_worst_case_debit_per_rollover_by_direction": {"BUY": 20.0, "SELL": 0.0}}

    def check(self, *, symbol="BTCUSD", now=NOW):
        return self.fn(API, {"swap_snapshot": self.snap}, symbol, self.info, self.tick,
                       now, now + timedelta(hours=1), self.costs)

    def test_mode5_usd_verified_and_budget_exact(self):
        self.check()
        self.assertEqual(self.calls, [], "BTC swap USD no debe pasar por convertidor de puntos")

    def test_mode5_insufficient_reserve_blocks(self):
        self.costs["swap_worst_case_debit_per_rollover_by_direction"]["BUY"] = 19.99
        with self.assertRaisesRegex(ValueError, "reserva monetaria"):
            self.check()

    def test_mode5_wrong_profit_currency_blocks(self):
        self.info.currency_profit = "JPY"
        with self.assertRaisesRegex(ValueError, "sin acreditar"):
            self.check()

    def test_mode5_missing_unit_attestation_blocks(self):
        del self.snap["swap_amount_unit"]
        with self.assertRaisesRegex(ValueError, "sin acreditar"):
            self.check()

    def test_mode5_unmatched_contract_size_blocks(self):
        self.info.trade_contract_size = 10.0
        with self.assertRaisesRegex(ValueError, "sin acreditar"):
            self.check()

    def test_mode5_non_btc_symbol_blocks(self):
        self.info.name = "EURUSD"
        with self.assertRaisesRegex(ValueError, "sin modelo monetario"):
            self.check(symbol="EURUSD")

    def test_mode5_changed_swap_long_blocks(self):
        self.info.swap_long = -21.0
        with self.assertRaisesRegex(ValueError, "cambió la tasa"):
            self.check()

    def test_mode5_nonfinite_swap_blocks(self):
        self.info.swap_long = float("inf")
        with self.assertRaisesRegex(ValueError, "cambió la tasa"):
            self.check()

    def test_mode5_snapshot_expired_blocks(self):
        self.snap["as_of_utc"] = (NOW - timedelta(hours=25)).isoformat()
        with self.assertRaisesRegex(ValueError, "vigencia"):
            self.check()

    def test_mode5_changed_rollover_blocks(self):
        self.info.swap_rollover3days = 3
        with self.assertRaisesRegex(ValueError, "calendario"):
            self.check()

    def test_mode5_unsupported_mode_blocks(self):
        self.info.swap_mode = 6
        self.snap["mode"] = 6
        with self.assertRaisesRegex(ValueError, "sin modelo monetario"):
            self.check()

    def test_points_path_still_uses_original_converter(self):
        self.info.name = "EURUSD"
        self.info.swap_mode = 1
        self.info.swap_long = -1.0
        self.info.swap_short = 0.0
        self.snap["mode"] = 1
        self.snap["BUY"] = -1.0
        self.snap["SELL"] = 0.0
        self.costs["swap_worst_case_debit_per_rollover_by_direction"]["BUY"] = 2.0
        self.check(symbol="EURUSD")
        self.assertEqual(len(self.calls), 2)
        self.assertTrue(all(row["swap_mode"] == "points" for row in self.calls))

    def test_points_insufficient_reserve_still_blocks(self):
        self.info.name = "EURUSD"
        self.info.swap_mode = 1
        self.info.swap_long = -1.0
        self.snap["mode"] = 1
        self.snap["BUY"] = -1.0
        self.costs["swap_worst_case_debit_per_rollover_by_direction"]["BUY"] = 1.0
        with self.assertRaisesRegex(ValueError, "reserva monetaria"):
            self.check(symbol="EURUSD")

    def test_missing_swap_snapshot_still_blocks(self):
        with self.assertRaisesRegex(ValueError, "vigencia"):
            self.fn(API, {"swap_snapshot": None}, "BTCUSD", self.info, self.tick,
                    NOW, NOW + timedelta(hours=1), self.costs)


if __name__ == "__main__":
    unittest.main(verbosity=2)
