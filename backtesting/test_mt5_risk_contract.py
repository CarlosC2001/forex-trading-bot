"""Mock-only tests of the isolated MT5 sizing/fill-reconciliation contract."""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from .mt5_risk_contract import (
    ExecutionCosts,
    reconcile_confirmed_fill,
    size_with_mt5_adverse_budget,
)


class FakeMT5:
    ORDER_TYPE_BUY = 0
    ORDER_TYPE_SELL = 1
    POSITION_TYPE_BUY = 0
    POSITION_TYPE_SELL = 1
    SYMBOL_TRADE_MODE_DISABLED = 0
    SYMBOL_TRADE_MODE_LONGONLY = 1
    SYMBOL_TRADE_MODE_SHORTONLY = 2
    SYMBOL_TRADE_MODE_CLOSEONLY = 3
    SYMBOL_TRADE_MODE_FULL = 4
    TRADE_RETCODE_DONE = 10009
    TRADE_RETCODE_DONE_PARTIAL = 10010

    def __init__(self, *, currency="USD", multiplier=1.0):
        self.multiplier = multiplier
        self.info = SimpleNamespace(
            point=0.00001,
            trade_tick_size=0.00001,
            digits=5,
            trade_contract_size=100_000.0,
            trade_tick_value_loss=1.0,
            trade_tick_value_profit=1.0,
            volume_min=0.01,
            volume_max=100.0,
            volume_step=0.01,
            volume_limit=0.0,
            trade_stops_level=0,
            trade_freeze_level=0,
            trade_mode=self.SYMBOL_TRADE_MODE_FULL,
            currency_base="EUR",
            currency_profit="USD",
            currency_margin="USD",
        )
        self.account = SimpleNamespace(currency=currency, margin_mode=0, equity=10_000.0, margin_free=10_000.0)
        self.margin_free = 10_000.0
        self.profit_none = False
        self.profit_raises = False
        self.margin_none = False
        self.position_query_none = False
        self.positions = []
        self.last_error_value = (1, "mock calculation error")
        self.profit_calls = []

    def symbol_info(self, symbol):
        return self.info

    def account_info(self):
        return self.account

    def last_error(self):
        return self.last_error_value

    def order_calc_profit(self, action, symbol, volume, entry, exit_price):
        self.profit_calls.append((action, symbol, volume, entry, exit_price))
        if self.profit_raises:
            raise RuntimeError("mock valuation failure")
        if self.profit_none:
            return None
        move = exit_price - entry if action == self.ORDER_TYPE_BUY else entry - exit_price
        return move * float(volume) * float(self.info.trade_contract_size) * self.multiplier

    def order_calc_margin(self, action, symbol, volume, price):
        if self.margin_none:
            return None
        return float(volume) * 100.0

    def positions_get(self, *, symbol=None):
        if self.position_query_none:
            return None
        return tuple(self.positions)


def _costs(currency="USD", *, commission=0.0, fee=0.0):
    return ExecutionCosts(
        commission_entry_per_lot=commission,
        commission_exit_per_lot=commission,
        fee_entry_per_lot=fee,
        fee_exit_per_lot=fee,
        currency=currency,
    )


def _size(api, direction="BUY", *, bid=1.10000, ask=1.10020, sl=1.09900, **kwargs):
    equity = kwargs.pop("equity", 10_000.0)
    aggregate_remaining = kwargs.pop("aggregate_risk_remaining_money", 100.0)
    margin_free = kwargs.pop("margin_free_money", api.margin_free)
    return size_with_mt5_adverse_budget(
        api,
        symbol="EURUSD",
        direction=direction,
        bid=bid,
        ask=ask,
        stop_loss=sl,
        equity=equity,
        aggregate_risk_remaining_money=aggregate_remaining,
        margin_free_money=margin_free,
        entry_slippage_budget_points=kwargs.pop("entry_slippage_budget_points", 5.0),
        stop_slippage_budget_points=kwargs.pop("stop_slippage_budget_points", 5.0),
        costs=kwargs.pop("costs", _costs(api.account.currency)),
        **kwargs,
    )


def _position(api, *, direction="BUY", price=1.10025, volume=0.19, sl=1.09900, tp=1.11000, ticket=321, magic=123456):
    return SimpleNamespace(
        ticket=ticket,
        identifier=ticket,
        magic=magic,
        type=api.POSITION_TYPE_BUY if direction == "BUY" else api.POSITION_TYPE_SELL,
        volume=volume,
        price_open=price,
        sl=sl,
        tp=tp,
    )


def _result(api, *, partial=False, price=1.10025, volume=0.19, order=321):
    return SimpleNamespace(
        retcode=api.TRADE_RETCODE_DONE_PARTIAL if partial else api.TRADE_RETCODE_DONE,
        order=order,
        position=order,
        deal=654,
        price=price,
        volume=volume,
    )


def _reconcile(api, result, *, pos=None, positions=None, direction="BUY", risk_budget=25.0, aggregate_remaining=100.0, costs=None):
    api.positions = positions if positions is not None else ([] if pos is None else [pos])
    return reconcile_confirmed_fill(
        api,
        symbol="EURUSD",
        direction=direction,
        order_result=result,
        requested_sl=1.09900 if direction == "BUY" else 1.10120,
        requested_tp=1.11000 if direction == "BUY" else 1.09000,
        risk_budget_money=risk_budget,
        aggregate_risk_remaining_money=aggregate_remaining,
        stop_slippage_budget_points=5.0,
        costs=costs or _costs(api.account.currency),
        bot_magic=123456,
    )


class Mt5RiskSizingContractTests(unittest.TestCase):
    def test_buy_normal_uses_ask_and_adverse_prices(self):
        api = FakeMT5()
        result = _size(api)
        self.assertTrue(result.accepted, result.rejection_reason)
        self.assertEqual(result.quote_price, 1.10020)
        self.assertEqual(result.adverse_entry_price, 1.10025)
        self.assertEqual(result.adverse_stop_price, 1.09895)
        self.assertLessEqual(result.adverse_risk_money, result.risk_target_money)

    def test_sell_normal_uses_bid_and_adverse_prices(self):
        api = FakeMT5()
        result = _size(api, "SELL", sl=1.10120)
        self.assertTrue(result.accepted, result.rejection_reason)
        self.assertEqual(result.quote_price, 1.10000)
        self.assertEqual(result.adverse_entry_price, 1.09995)
        self.assertEqual(result.adverse_stop_price, 1.10125)
        self.assertLessEqual(result.adverse_risk_money, result.risk_target_money)

    def test_spread_is_in_bid_ask_prices_and_not_added_twice(self):
        api = FakeMT5()
        result = _size(api, entry_slippage_budget_points=0.0, stop_slippage_budget_points=0.0)
        self.assertTrue(result.accepted, result.rejection_reason)
        self.assertAlmostEqual(result.risk_per_lot_money, 120.0, places=5)
        self.assertAlmostEqual(result.spread_price, 0.00020, places=8)
        self.assertEqual(result.round_trip_cost_per_lot_money, 0.0)

    def test_outward_rounding_uses_tick_size_separately_from_point(self):
        api = FakeMT5()
        api.info.point = 0.01
        api.info.trade_tick_size = 0.05
        api.info.digits = 2
        api.info.trade_contract_size = 1_000.0
        result = _size(
            api,
            bid=100.05,
            ask=100.10,
            sl=99.00,
            entry_slippage_budget_points=1.0,
            stop_slippage_budget_points=1.0,
        )
        self.assertTrue(result.accepted, result.rejection_reason)
        self.assertEqual(result.adverse_entry_price, 100.15)
        self.assertEqual(result.adverse_stop_price, 98.95)

    def test_account_currency_conversion_is_delegated_to_mt5(self):
        api = FakeMT5(currency="EUR", multiplier=0.9)
        api.info.currency_profit = "USD"
        result = _size(api, costs=_costs("EUR"))
        self.assertTrue(result.accepted, result.rejection_reason)
        self.assertEqual(result.account_currency, "EUR")
        self.assertLessEqual(result.adverse_risk_money, 25.0)
        self.assertGreater(result.volume, 0.0)

    def test_sizing_uses_stricter_fresh_account_equity_and_free_margin(self):
        api = FakeMT5()
        api.account.equity = 2_000.0
        api.account.margin_free = 1.0
        result = _size(api, equity=10_000.0, margin_free_money=10_000.0)
        self.assertFalse(result.accepted)
        self.assertEqual(result.rejection_reason, "insufficient_free_margin")
        self.assertEqual(result.account_equity_money, 2_000.0)
        self.assertEqual(result.margin_free_money, 1.0)

    def test_missing_account_equity_fails_closed(self):
        api = FakeMT5()
        api.account.equity = None
        result = _size(api)
        self.assertFalse(result.accepted)
        self.assertEqual(result.rejection_reason, "account_equity_unavailable")

    def test_explicit_costs_are_reserved_without_adding_spread_again(self):
        api = FakeMT5()
        no_costs = _size(api, entry_slippage_budget_points=0.0, stop_slippage_budget_points=0.0)
        with_costs = _size(
            api,
            entry_slippage_budget_points=0.0,
            stop_slippage_budget_points=0.0,
            costs=_costs(commission=3.5, fee=0.25),
        )
        self.assertTrue(no_costs.accepted)
        self.assertTrue(with_costs.accepted)
        self.assertLessEqual(with_costs.volume, no_costs.volume)
        self.assertEqual(with_costs.round_trip_cost_per_lot_money, 7.5)
        self.assertEqual(with_costs.spread_price, no_costs.spread_price)

    def test_unknown_cost_currency_or_amount_rejects(self):
        api = FakeMT5()
        result = _size(api, costs=ExecutionCosts(None, 0.0, 0.0, 0.0, "USD"))
        self.assertFalse(result.accepted)
        self.assertEqual(
            result.rejection_reason,
            "execution_costs_must_be_explicit_non_negative_account_currency",
        )

    def test_volume_minimum_and_step_round_down(self):
        api = FakeMT5()
        zero_slip = _size(api, entry_slippage_budget_points=0.0, stop_slippage_budget_points=0.0)
        self.assertEqual(zero_slip.volume, 0.20)
        self.assertEqual(round((zero_slip.volume - api.info.volume_min) / api.info.volume_step), 19)
        too_small = size_with_mt5_adverse_budget(
            api,
            symbol="EURUSD",
            direction="BUY",
            bid=1.1,
            ask=1.1002,
            stop_loss=1.099,
            equity=100.0,
            aggregate_risk_remaining_money=100.0,
            margin_free_money=1000.0,
            entry_slippage_budget_points=5.0,
            stop_slippage_budget_points=5.0,
            costs=_costs(),
        )
        self.assertFalse(too_small.accepted)
        self.assertIn("minimum_volume", too_small.rejection_reason)

    def test_insufficient_margin_rejects_before_any_order_action(self):
        api = FakeMT5()
        api.margin_free = 1.0
        result = _size(api)
        self.assertFalse(result.accepted)
        self.assertEqual(result.rejection_reason, "insufficient_free_margin")

    def test_order_calc_profit_none_fails_closed_with_mt5_error(self):
        api = FakeMT5()
        api.profit_none = True
        result = _size(api)
        self.assertFalse(result.accepted)
        self.assertEqual(result.rejection_reason, "order_calc_profit_unavailable")
        self.assertEqual(result.mt5_error, api.last_error_value)

    def test_order_calc_profit_exception_fails_closed_with_mt5_error(self):
        api = FakeMT5()
        api.profit_raises = True
        result = _size(api)
        self.assertFalse(result.accepted)
        self.assertEqual(result.rejection_reason, "order_calc_profit_exception")
        self.assertEqual(result.mt5_error, api.last_error_value)

    def test_daily_and_aggregate_limits_reject_pre_send(self):
        api = FakeMT5()
        daily = _size(api, daily_loss_permitted=False)
        self.assertFalse(daily.accepted)
        self.assertEqual(daily.rejection_reason, "daily_loss_limit")
        aggregate = _size(api, aggregate_risk_remaining_money=0.0)
        self.assertFalse(aggregate.accepted)
        self.assertEqual(aggregate.rejection_reason, "aggregate_risk_exhausted")

    def test_fill_better_than_budget_is_recalculated_at_actual_price(self):
        api = FakeMT5()
        pos = _position(api, price=1.10015, volume=0.19)
        result = _reconcile(api, _result(api, price=1.10015), pos=pos)
        self.assertEqual(result.status, "within_budget")
        self.assertLessEqual(result.risk_estimate_money, 25.0)
        self.assertEqual(result.actual_entry_price, 1.10015)
        self.assertEqual(result.account_margin_mode, 0)

    def test_fill_worse_than_budget_creates_risk_excess_and_blocks_entries(self):
        api = FakeMT5()
        pos = _position(api, price=1.10030, volume=0.20)
        result = _reconcile(api, _result(api, price=1.10030, volume=0.20), pos=pos)
        self.assertEqual(result.status, "risk_excess")
        self.assertGreater(result.risk_excess_money, 0.0)
        self.assertTrue(result.block_new_entries)
        self.assertTrue(result.alert_required)
        self.assertFalse(result.automatic_close_performed)

    def test_partial_fill_reconciles_actual_volume_without_retry(self):
        api = FakeMT5()
        pos = _position(api, price=1.10025, volume=0.10)
        result = _reconcile(api, _result(api, partial=True, volume=0.10), pos=pos)
        self.assertEqual(result.status, "partial_within_budget")
        self.assertEqual(result.actual_volume, 0.10)
        self.assertTrue(result.execution_was_partial)
        self.assertTrue(result.entry_attempt_consumed)
        self.assertFalse(result.automatic_close_performed)

    def test_ambiguous_execution_response_never_claims_rejection_or_retries(self):
        api = FakeMT5()
        ambiguous = SimpleNamespace(retcode=10008, order=321, volume=0.19, price=1.10025)
        result = _reconcile(api, ambiguous)
        self.assertEqual(result.status, "uncertain")
        self.assertTrue(result.block_new_entries)
        self.assertIn("cannot prove rejection", result.rejection_reason)
        self.assertFalse(result.automatic_close_performed)

    def test_sl_tp_unconfirmed_blocks_and_does_not_auto_close(self):
        api = FakeMT5()
        pos = _position(api, sl=0.0, tp=0.0)
        result = _reconcile(api, _result(api), pos=pos)
        self.assertEqual(result.status, "protection_unconfirmed")
        self.assertTrue(result.block_new_entries)
        self.assertTrue(result.alert_required)
        self.assertFalse(result.automatic_close_performed)

    def test_position_query_failure_after_confirmed_fill_is_uncertain(self):
        api = FakeMT5()
        api.position_query_none = True
        result = _reconcile(api, _result(api))
        self.assertEqual(result.status, "uncertain")
        self.assertTrue(result.block_new_entries)
        self.assertEqual(result.rejection_reason, "position_query_failed_after_confirmed_execution")

    def test_multiple_candidate_positions_are_not_guessed(self):
        api = FakeMT5()
        candidates = [
            _position(api, ticket=322),
            _position(api, ticket=323),
        ]
        result = _reconcile(api, _result(api, order=999), positions=candidates)
        self.assertEqual(result.status, "uncertain")
        self.assertEqual(
            result.rejection_reason,
            "position_not_identified_uniquely_by_magic_symbol_and_direction",
        )
        self.assertTrue(result.block_new_entries)

    def test_post_fill_aggregate_remaining_is_enforced(self):
        api = FakeMT5()
        pos = _position(api, price=1.10025, volume=0.19)
        result = _reconcile(api, _result(api), pos=pos, aggregate_remaining=10.0)
        self.assertEqual(result.status, "risk_excess")
        self.assertGreater(result.aggregate_excess_money, 0.0)

    def test_margin_calculation_error_rejects(self):
        api = FakeMT5()
        api.margin_none = True
        result = _size(api)
        self.assertFalse(result.accepted)
        self.assertEqual(result.rejection_reason, "order_calc_margin_unavailable")


if __name__ == "__main__":
    unittest.main()
