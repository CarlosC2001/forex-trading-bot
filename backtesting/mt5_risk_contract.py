"""Mockable MT5 risk-sizing contract for future DEMO integration.

This module is deliberately isolated from order_manager.py. It never sends,
modifies, or closes orders. Money valuation is delegated to MT5's
order_calc_profit/order_calc_margin APIs using the active account environment.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR

from config import RISK_PER_TRADE_PCT


@dataclass(frozen=True)
class ExecutionCosts:
    """Explicit per-lot commissions/fees, all denominated in account currency."""

    commission_entry_per_lot: float | None
    commission_exit_per_lot: float | None
    fee_entry_per_lot: float | None
    fee_exit_per_lot: float | None
    currency: str

    def validate(self, account_currency: str) -> tuple[float, float, float, float]:
        if not self.currency or self.currency.upper() != account_currency.upper():
            raise ValueError("cost_currency_must_match_account_currency")
        values = (
            self.commission_entry_per_lot,
            self.commission_exit_per_lot,
            self.fee_entry_per_lot,
            self.fee_exit_per_lot,
        )
        if any(value is None or not _finite(value) or float(value) < 0 for value in values):
            raise ValueError("execution_costs_must_be_explicit_non_negative_account_currency")
        return tuple(float(value) for value in values)


@dataclass(frozen=True)
class RiskSizingDecision:
    accepted: bool
    symbol: str
    direction: str
    account_currency: str | None = None
    account_currency_base: str | None = None
    account_currency_profit: str | None = None
    account_currency_margin: str | None = None
    trade_calc_mode: int | None = None
    account_equity_money: float | None = None
    margin_free_money: float | None = None
    volume: float | None = None
    risk_target_money: float | None = None
    adverse_risk_money: float | None = None
    margin_required_money: float | None = None
    rejection_reason: str | None = None
    mt5_error: object | None = None
    quote_price: float | None = None
    adverse_entry_price: float | None = None
    stop_price: float | None = None
    adverse_stop_price: float | None = None
    risk_per_lot_money: float | None = None
    round_trip_cost_per_lot_money: float | None = None
    point: float | None = None
    tick_size: float | None = None
    tick_value_profit: float | None = None
    tick_value_loss: float | None = None
    contract_size: float | None = None
    volume_min: float | None = None
    volume_max: float | None = None
    volume_step: float | None = None
    spread_price: float | None = None


@dataclass(frozen=True)
class FillRiskAssessment:
    status: str
    symbol: str
    direction: str
    block_new_entries: bool
    alert_required: bool
    automatic_close_performed: bool
    actual_volume: float | None = None
    actual_entry_price: float | None = None
    actual_sl: float | None = None
    actual_tp: float | None = None
    risk_estimate_money: float | None = None
    risk_budget_money: float | None = None
    aggregate_risk_remaining_money: float | None = None
    risk_excess_money: float | None = None
    aggregate_excess_money: float | None = None
    position_ticket: int | None = None
    account_currency: str | None = None
    account_margin_mode: int | None = None
    rejection_reason: str | None = None
    mt5_error: object | None = None
    action_required: str | None = None
    execution_was_partial: bool = False
    entry_attempt_consumed: bool = True


def _finite(value) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError, OverflowError):
        return False


def _last_error(api):
    try:
        return api.last_error()
    except Exception:
        return None


def _reject(
    symbol: str,
    direction: str,
    reason: str,
    api=None,
    *,
    include_mt5_error: bool = False,
    **fields,
) -> RiskSizingDecision:
    return RiskSizingDecision(
        accepted=False,
        symbol=symbol,
        direction=direction,
        rejection_reason=reason,
        mt5_error=_last_error(api) if api is not None and include_mt5_error else None,
        **fields,
    )


def _round_price(price: float, tick_size: float, digits: int, *, upward: bool) -> float:
    rounding = ROUND_CEILING if upward else ROUND_FLOOR
    quotient = Decimal(str(price)) / Decimal(str(tick_size))
    units = quotient.to_integral_value(rounding=rounding)
    return round(float(units * Decimal(str(tick_size))), int(digits))


def _floor_volume(raw: float, minimum: float, maximum: float, step: float) -> float:
    if raw < minimum:
        return 0.0
    capped = min(raw, maximum)
    min_d, step_d = Decimal(str(minimum)), Decimal(str(step))
    n_steps = ((Decimal(str(capped)) - min_d) / step_d).to_integral_value(rounding=ROUND_FLOOR)
    result = min_d + max(0, int(n_steps)) * step_d
    decimal_places = max(0, -step_d.normalize().as_tuple().exponent)
    return round(float(result), min(10, decimal_places))


def _action_for(api, direction: str):
    name = "ORDER_TYPE_BUY" if direction == "BUY" else "ORDER_TYPE_SELL"
    if not hasattr(api, name):
        raise ValueError("mt5_order_type_constant_missing")
    return getattr(api, name)


def _trade_direction_allowed(api, info, direction: str) -> bool:
    mode = getattr(info, "trade_mode", None)
    if mode is None:
        return False
    disabled = getattr(api, "SYMBOL_TRADE_MODE_DISABLED", object())
    long_only = getattr(api, "SYMBOL_TRADE_MODE_LONGONLY", object())
    short_only = getattr(api, "SYMBOL_TRADE_MODE_SHORTONLY", object())
    close_only = getattr(api, "SYMBOL_TRADE_MODE_CLOSEONLY", object())
    full = getattr(api, "SYMBOL_TRADE_MODE_FULL", object())
    if mode in (disabled, close_only):
        return False
    if mode == long_only:
        return direction == "BUY"
    if mode == short_only:
        return direction == "SELL"
    return mode == full


def size_with_mt5_adverse_budget(
    api,
    *,
    symbol: str,
    direction: str,
    bid: float,
    ask: float,
    stop_loss: float,
    equity: float,
    aggregate_risk_remaining_money: float,
    margin_free_money: float,
    entry_slippage_budget_points: float,
    stop_slippage_budget_points: float,
    costs: ExecutionCosts,
    daily_loss_permitted: bool = True,
    symbol_volume_remaining: float | None = None,
    max_backoff_steps: int = 256,
) -> RiskSizingDecision:
    """Return a lot sized with MT5 monetary valuation; never send an order.

    ``bid``/``ask`` and ``stop_loss`` must already have passed the production
    quote/spread/SL/TP checks. The selected entry side and stop side carry the
    spread in their prices. No extra spread charge is added.
    """
    direction = str(direction).upper()
    if direction not in {"BUY", "SELL"}:
        return _reject(symbol, direction, "invalid_direction", api)
    if not daily_loss_permitted:
        return _reject(symbol, direction, "daily_loss_limit", api)
    if not all(_finite(v) for v in (bid, ask, stop_loss, equity, aggregate_risk_remaining_money, margin_free_money)):
        return _reject(symbol, direction, "invalid_quote_equity_or_budget", api)
    bid, ask, stop_loss = float(bid), float(ask), float(stop_loss)
    equity = float(equity)
    aggregate_remaining = float(aggregate_risk_remaining_money)
    margin_free = float(margin_free_money)
    if bid <= 0 or ask < bid or stop_loss <= 0 or equity <= 0 or margin_free < 0:
        return _reject(symbol, direction, "invalid_quote_equity_or_budget", api)
    if aggregate_remaining <= 0:
        return _reject(symbol, direction, "aggregate_risk_exhausted", api)
    if not _finite(entry_slippage_budget_points) or float(entry_slippage_budget_points) < 0:
        return _reject(symbol, direction, "invalid_entry_slippage_budget", api)
    if not _finite(stop_slippage_budget_points) or float(stop_slippage_budget_points) < 0:
        return _reject(symbol, direction, "invalid_stop_slippage_budget", api)

    try:
        info = api.symbol_info(symbol)
        account = api.account_info()
    except Exception:
        return _reject(symbol, direction, "mt5_symbol_or_account_query_failed", api, include_mt5_error=True)
    if info is None:
        return _reject(symbol, direction, "symbol_info_unavailable", api, include_mt5_error=True)
    if account is None:
        return _reject(symbol, direction, "account_info_unavailable", api, include_mt5_error=True)
    currency = str(getattr(account, "currency", "") or "").strip()
    if not currency:
        return _reject(symbol, direction, "account_currency_unavailable", api)
    account_equity = getattr(account, "equity", None)
    account_margin_free = getattr(account, "margin_free", None)
    if not _finite(account_equity) or float(account_equity) <= 0:
        return _reject(symbol, direction, "account_equity_unavailable", api, account_currency=currency)
    if not _finite(account_margin_free) or float(account_margin_free) < 0:
        return _reject(symbol, direction, "account_free_margin_unavailable", api, account_currency=currency)
    # A caller-supplied snapshot may have become stale or optimistic. Use the
    # stricter of its values and the account snapshot fetched here.
    equity = min(equity, float(account_equity))
    margin_free = min(margin_free, float(account_margin_free))
    if not _trade_direction_allowed(api, info, direction):
        return _reject(symbol, direction, "symbol_trade_mode_rejects_direction", api, account_currency=currency)

    required = ("point", "trade_tick_size", "trade_contract_size", "volume_min", "volume_max", "volume_step", "digits")
    try:
        values = {key: getattr(info, key) for key in required}
        point = float(values["point"])
        tick_size = float(values["trade_tick_size"])
        contract_size = float(values["trade_contract_size"])
        volume_min = float(values["volume_min"])
        volume_max = float(values["volume_max"])
        volume_step = float(values["volume_step"])
        digits = int(values["digits"])
        tick_value_loss_raw = getattr(info, "trade_tick_value_loss", None)
        tick_value_loss = None if tick_value_loss_raw is None else float(tick_value_loss_raw)
        tick_value_profit_raw = getattr(info, "trade_tick_value_profit", None)
        tick_value_profit = None if tick_value_profit_raw is None else float(tick_value_profit_raw)
    except (AttributeError, TypeError, ValueError, OverflowError):
        return _reject(symbol, direction, "symbol_specification_unavailable", api, account_currency=currency)
    positive = (point, tick_size, contract_size, volume_min, volume_max, volume_step)
    if any(not _finite(v) or v <= 0 for v in positive) or volume_max < volume_min or digits < 0 or digits > 12:
        return _reject(symbol, direction, "invalid_symbol_specification", api, account_currency=currency)
    if tick_value_loss is not None and (not _finite(tick_value_loss) or tick_value_loss < 0):
        return _reject(symbol, direction, "invalid_tick_value_loss", api, account_currency=currency)
    if tick_value_profit is not None and (not _finite(tick_value_profit) or tick_value_profit < 0):
        return _reject(symbol, direction, "invalid_tick_value_profit", api, account_currency=currency)
    if symbol_volume_remaining is not None and (
        not _finite(symbol_volume_remaining) or float(symbol_volume_remaining) < 0
    ):
        return _reject(symbol, direction, "invalid_symbol_volume_remaining", api, account_currency=currency)

    volume_limit = float(getattr(info, "volume_limit", 0.0) or 0.0)
    if not _finite(volume_limit) or volume_limit < 0:
        return _reject(symbol, direction, "invalid_symbol_volume_limit", api, account_currency=currency)
    if volume_limit > 0 and symbol_volume_remaining is None:
        return _reject(symbol, direction, "symbol_volume_remaining_unknown", api, account_currency=currency)
    max_volume = min(volume_max, volume_limit, float(symbol_volume_remaining)) if volume_limit > 0 else volume_max

    if direction == "BUY" and stop_loss >= bid:
        return _reject(symbol, direction, "buy_stop_not_below_bid", api, account_currency=currency)
    if direction == "SELL" and stop_loss <= ask:
        return _reject(symbol, direction, "sell_stop_not_above_ask", api, account_currency=currency)
    min_stops = max(
        float(getattr(info, "trade_stops_level", 0.0) or 0.0),
        float(getattr(info, "trade_freeze_level", 0.0) or 0.0),
    ) * point
    min_stops = max(min_stops, tick_size)
    if (direction == "BUY" and bid - stop_loss + 1e-12 < min_stops) or (
        direction == "SELL" and stop_loss - ask + 1e-12 < min_stops
    ):
        return _reject(symbol, direction, "stop_inside_broker_distance", api, account_currency=currency)

    try:
        cost_parts = costs.validate(currency)
        action = _action_for(api, direction)
    except (AttributeError, TypeError, ValueError) as exc:
        return _reject(symbol, direction, str(exc) or "invalid_costs_or_mt5_constants", api, account_currency=currency)
    round_trip_cost_per_lot = sum(cost_parts)
    quote_price = ask if direction == "BUY" else bid
    sign_decimal = Decimal("1") if direction == "BUY" else Decimal("-1")
    point_decimal = Decimal(str(point))
    adverse_entry = _round_price(
        Decimal(str(quote_price)) + sign_decimal * Decimal(str(entry_slippage_budget_points)) * point_decimal,
        tick_size,
        digits,
        upward=(direction == "BUY"),
    )
    adverse_stop = _round_price(
        Decimal(str(stop_loss)) - sign_decimal * Decimal(str(stop_slippage_budget_points)) * point_decimal,
        tick_size,
        digits,
        upward=(direction == "SELL"),
    )
    if adverse_entry <= 0 or adverse_stop <= 0:
        return _reject(symbol, direction, "invalid_adverse_price", api, account_currency=currency)
    if (direction == "BUY" and adverse_stop >= adverse_entry) or (
        direction == "SELL" and adverse_stop <= adverse_entry
    ):
        return _reject(symbol, direction, "stop_not_loss_side_after_adverse_fill", api, account_currency=currency)

    risk_target = min(equity * float(RISK_PER_TRADE_PCT) / 100.0, aggregate_remaining)
    if not _finite(risk_target) or risk_target <= 0:
        return _reject(symbol, direction, "risk_budget_exhausted", api, account_currency=currency)
    try:
        unit_result = api.order_calc_profit(action, symbol, 1.0, adverse_entry, adverse_stop)
    except Exception:
        return _reject(symbol, direction, "order_calc_profit_exception", api, include_mt5_error=True, account_currency=currency)
    if unit_result is None:
        return _reject(symbol, direction, "order_calc_profit_unavailable", api, include_mt5_error=True, account_currency=currency)
    if not _finite(unit_result) or float(unit_result) >= 0:
        return _reject(symbol, direction, "invalid_adverse_loss_from_mt5", api, account_currency=currency)
    loss_per_lot = abs(float(unit_result))
    reserved_per_lot = loss_per_lot + round_trip_cost_per_lot
    if reserved_per_lot <= 0 or not _finite(reserved_per_lot):
        return _reject(symbol, direction, "invalid_risk_cost_model", api, account_currency=currency)
    raw_volume = min(max_volume, risk_target / reserved_per_lot)
    volume = _floor_volume(raw_volume, volume_min, max_volume, volume_step)
    if volume < volume_min - 1e-10 or volume <= 0:
        return _reject(
            symbol,
            direction,
            "minimum_volume_exceeds_risk_budget_or_symbol_limit",
            api,
            account_currency=currency,
            account_currency_base=getattr(info, "currency_base", None),
            account_currency_profit=getattr(info, "currency_profit", None),
            account_currency_margin=getattr(info, "currency_margin", None),
            trade_calc_mode=getattr(info, "trade_calc_mode", None),
            account_equity_money=equity,
            margin_free_money=margin_free,
            risk_target_money=risk_target,
            quote_price=quote_price,
            adverse_entry_price=adverse_entry,
            stop_price=stop_loss,
            adverse_stop_price=adverse_stop,
            point=point,
            tick_size=tick_size,
            tick_value_profit=tick_value_profit,
            tick_value_loss=tick_value_loss,
            contract_size=contract_size,
            volume_min=volume_min,
            volume_max=max_volume,
            volume_step=volume_step,
            spread_price=ask - bid,
        )

    # Re-check each normalized candidate through MT5. If the cash model is
    # nonlinear at the chosen size, step down; never round upward to fit.
    tolerance = max(0.01, risk_target * 1e-6)
    candidate_result = None
    for _ in range(max(1, int(max_backoff_steps))):
        try:
            candidate_result = api.order_calc_profit(action, symbol, volume, adverse_entry, adverse_stop)
        except Exception:
            return _reject(symbol, direction, "order_calc_profit_candidate_exception", api, include_mt5_error=True, account_currency=currency)
        if candidate_result is None:
            return _reject(symbol, direction, "order_calc_profit_candidate_unavailable", api, include_mt5_error=True, account_currency=currency)
        if not _finite(candidate_result) or float(candidate_result) >= 0:
            return _reject(symbol, direction, "invalid_candidate_loss_from_mt5", api, account_currency=currency)
        adverse_risk = abs(float(candidate_result)) + volume * round_trip_cost_per_lot
        if adverse_risk <= risk_target + tolerance:
            break
        volume = _floor_volume(volume - volume_step, volume_min, max_volume, volume_step)
        if volume < volume_min - 1e-10:
            return _reject(symbol, direction, "minimum_volume_exceeds_risk_budget", api, account_currency=currency)
    else:
        return _reject(symbol, direction, "volume_risk_search_exhausted", api, account_currency=currency)

    margins = []
    for price in (quote_price, adverse_entry):
        try:
            margin_value = api.order_calc_margin(action, symbol, volume, price)
        except Exception:
            return _reject(symbol, direction, "order_calc_margin_exception", api, include_mt5_error=True, account_currency=currency)
        if margin_value is None:
            return _reject(symbol, direction, "order_calc_margin_unavailable", api, include_mt5_error=True, account_currency=currency)
        if not _finite(margin_value) or float(margin_value) < 0:
            return _reject(symbol, direction, "invalid_margin_from_mt5", api, account_currency=currency)
        margins.append(float(margin_value))
    margin_required = max(margins)
    if margin_required > margin_free + tolerance:
        return _reject(
            symbol,
            direction,
            "insufficient_free_margin",
            api,
            account_currency=currency,
            account_currency_base=getattr(info, "currency_base", None),
            account_currency_profit=getattr(info, "currency_profit", None),
            account_currency_margin=getattr(info, "currency_margin", None),
            trade_calc_mode=getattr(info, "trade_calc_mode", None),
            account_equity_money=equity,
            margin_free_money=margin_free,
            volume=volume,
            risk_target_money=risk_target,
            adverse_risk_money=adverse_risk,
            margin_required_money=margin_required,
            quote_price=quote_price,
            adverse_entry_price=adverse_entry,
            stop_price=stop_loss,
            adverse_stop_price=adverse_stop,
            risk_per_lot_money=loss_per_lot,
            round_trip_cost_per_lot_money=round_trip_cost_per_lot,
            point=point,
            tick_size=tick_size,
            tick_value_loss=tick_value_loss,
            contract_size=contract_size,
            volume_min=volume_min,
            volume_max=max_volume,
            volume_step=volume_step,
            spread_price=ask - bid,
        )

    return RiskSizingDecision(
        accepted=True,
        symbol=symbol,
        direction=direction,
        account_currency=currency,
        account_currency_base=getattr(info, "currency_base", None),
        account_currency_profit=getattr(info, "currency_profit", None),
        account_currency_margin=getattr(info, "currency_margin", None),
        trade_calc_mode=getattr(info, "trade_calc_mode", None),
        account_equity_money=equity,
        margin_free_money=margin_free,
        volume=volume,
        risk_target_money=risk_target,
        adverse_risk_money=adverse_risk,
        margin_required_money=margin_required,
        quote_price=quote_price,
        adverse_entry_price=adverse_entry,
        stop_price=stop_loss,
        adverse_stop_price=adverse_stop,
        risk_per_lot_money=loss_per_lot,
        round_trip_cost_per_lot_money=round_trip_cost_per_lot,
        point=point,
        tick_size=tick_size,
        tick_value_profit=tick_value_profit,
        tick_value_loss=tick_value_loss,
        contract_size=contract_size,
        volume_min=volume_min,
        volume_max=max_volume,
        volume_step=volume_step,
        spread_price=ask - bid,
    )


def _fill_assessment(
    status,
    symbol,
    direction,
    *,
    reason,
    api=None,
    include_mt5_error: bool = False,
    **fields,
) -> FillRiskAssessment:
    action_required = fields.pop(
        "action_required", "reconcile broker state; no retry and no automatic close"
    )
    return FillRiskAssessment(
        status=status,
        symbol=symbol,
        direction=direction,
        block_new_entries=True,
        alert_required=True,
        automatic_close_performed=False,
        rejection_reason=reason,
        mt5_error=_last_error(api) if api is not None and include_mt5_error else None,
        action_required=action_required,
        **fields,
    )


def reconcile_confirmed_fill(
    api,
    *,
    symbol: str,
    direction: str,
    order_result,
    requested_sl: float,
    requested_tp: float,
    risk_budget_money: float,
    aggregate_risk_remaining_money: float,
    stop_slippage_budget_points: float,
    costs: ExecutionCosts,
    bot_magic: int,
) -> FillRiskAssessment:
    """Reconcile confirmed fills and calculate actual-currency stop exposure.

    This function reads positions only. Ambiguous fills remain uncertain even
    when a query currently returns no matching position; callers must reconcile
    orders/deals before releasing an entry lock.
    """
    direction = str(direction).upper()
    if direction not in {"BUY", "SELL"}:
        return _fill_assessment("uncertain", symbol, direction, reason="invalid_direction", api=api)
    partial_code = getattr(api, "TRADE_RETCODE_DONE_PARTIAL", object())
    done_code = getattr(api, "TRADE_RETCODE_DONE", object())
    result_code = getattr(order_result, "retcode", None) if order_result is not None else None
    is_partial = result_code == partial_code
    if order_result is None or result_code not in (done_code, partial_code):
        try:
            observed = api.positions_get(symbol=symbol)
        except Exception:
            observed = None
        return _fill_assessment(
            "uncertain",
            symbol,
            direction,
            reason="execution_response_ambiguous; position observation cannot prove rejection",
            api=api,
            execution_was_partial=False,
            position_ticket=None,
            action_required="keep persistent entry lock; reconcile order/deal history and positions; do not retry",
        )
    if not all(_finite(v) for v in (requested_sl, requested_tp, risk_budget_money, aggregate_risk_remaining_money, stop_slippage_budget_points)):
        return _fill_assessment("uncertain", symbol, direction, reason="invalid_reconciliation_inputs", api=api)
    if risk_budget_money <= 0 or aggregate_risk_remaining_money <= 0 or stop_slippage_budget_points < 0:
        return _fill_assessment("uncertain", symbol, direction, reason="invalid_risk_budget", api=api)
    try:
        positions = api.positions_get(symbol=symbol)
    except Exception:
        positions = None
    if positions is None:
        return _fill_assessment(
            "uncertain",
            symbol,
            direction,
            reason="position_query_failed_after_confirmed_execution",
            api=api,
            include_mt5_error=True,
            execution_was_partial=is_partial,
        )
    if not positions:
        return _fill_assessment(
            "uncertain",
            symbol,
            direction,
            reason="confirmed_deal_without_reconciled_position",
            api=api,
            execution_was_partial=is_partial,
            action_required="keep persistent entry lock; query deals/orders/positions again under recovery procedure; do not retry",
        )

    buy_position = getattr(api, "POSITION_TYPE_BUY", object())
    sell_position = getattr(api, "POSITION_TYPE_SELL", object())
    expected_type = buy_position if direction == "BUY" else sell_position
    candidates = [
        pos for pos in positions
        if getattr(pos, "magic", None) == bot_magic and getattr(pos, "type", None) == expected_type
    ]
    result_ids = {
        int(value)
        for value in (
            getattr(order_result, "order", 0),
            getattr(order_result, "position", 0),
        )
        if _finite(value) and int(value) > 0
    }
    exact = [
        pos for pos in candidates
        if int(getattr(pos, "ticket", 0) or 0) in result_ids
        or int(getattr(pos, "identifier", 0) or 0) in result_ids
    ]
    if len(exact) == 1:
        candidates = exact
    if len(candidates) != 1:
        return _fill_assessment(
            "uncertain",
            symbol,
            direction,
            reason="position_not_identified_uniquely_by_magic_symbol_and_direction",
            api=api,
            execution_was_partial=is_partial,
        )
    position = candidates[0]
    try:
        info = api.symbol_info(symbol)
        account = api.account_info()
    except Exception:
        info, account = None, None
    if info is None or account is None:
        return _fill_assessment(
            "uncertain",
            symbol,
            direction,
            reason="post_fill_symbol_or_account_query_failed",
            api=api,
            include_mt5_error=True,
            execution_was_partial=is_partial,
            position_ticket=int(getattr(position, "ticket", 0) or 0) or None,
        )
    account_margin_mode = getattr(account, "margin_mode", None)
    try:
        tick_size = float(info.trade_tick_size)
        point = float(info.point)
        digits = int(info.digits)
        volume_step = float(info.volume_step)
        volume = float(position.volume)
        result_volume = float(getattr(order_result, "volume", 0) or 0)
        entry = float(position.price_open)
        actual_sl = float(getattr(position, "sl", 0) or 0)
        actual_tp = float(getattr(position, "tp", 0) or 0)
        currency = str(getattr(account, "currency", "") or "").strip()
    except (AttributeError, TypeError, ValueError, OverflowError):
        return _fill_assessment("uncertain", symbol, direction, reason="post_fill_position_fields_invalid", api=api, execution_was_partial=is_partial)
    if not all(_finite(v) for v in (tick_size, point, volume_step, volume, entry, actual_sl, actual_tp)) or min(tick_size, point, volume_step, volume, entry) <= 0:
        return _fill_assessment("uncertain", symbol, direction, reason="post_fill_position_fields_invalid", api=api, execution_was_partial=is_partial)
    if result_volume > 0 and abs(result_volume - volume) > max(volume_step * 0.5, 1e-10):
        return _fill_assessment(
            "uncertain",
            symbol,
            direction,
            reason="broker_result_and_position_volume_do_not_reconcile",
            api=api,
            execution_was_partial=is_partial,
            actual_volume=volume,
            actual_entry_price=entry,
            position_ticket=int(getattr(position, "ticket", 0) or 0) or None,
        )
    if not currency:
        return _fill_assessment("uncertain", symbol, direction, reason="post_fill_account_currency_unavailable", api=api, execution_was_partial=is_partial)
    if actual_sl <= 0 or actual_tp <= 0:
        return _fill_assessment(
            "protection_unconfirmed",
            symbol,
            direction,
            reason="broker_position_has_no_confirmed_sl_or_tp",
            api=api,
            execution_was_partial=is_partial,
            actual_volume=volume,
            actual_entry_price=entry,
            actual_sl=actual_sl or None,
            actual_tp=actual_tp or None,
            position_ticket=int(getattr(position, "ticket", 0) or 0) or None,
            account_currency=currency,
            account_margin_mode=account_margin_mode,
            action_required="block entries, alert, preserve evidence, and await the separately authorized protection/emergency procedure",
        )
    price_tolerance = max(tick_size * 0.5, 10.0 ** (-digits) * 0.5) + 1e-12
    if abs(actual_sl - float(requested_sl)) > price_tolerance or abs(actual_tp - float(requested_tp)) > price_tolerance:
        return _fill_assessment(
            "protection_unconfirmed",
            symbol,
            direction,
            reason="broker_sl_or_tp_differs_from_requested_protection",
            api=api,
            execution_was_partial=is_partial,
            actual_volume=volume,
            actual_entry_price=entry,
            actual_sl=actual_sl,
            actual_tp=actual_tp,
            position_ticket=int(getattr(position, "ticket", 0) or 0) or None,
            account_currency=currency,
            account_margin_mode=account_margin_mode,
            action_required="block entries, alert, preserve evidence, and await the separately authorized protection/emergency procedure",
        )

    sign_decimal = Decimal("1") if direction == "BUY" else Decimal("-1")
    adverse_stop = _round_price(
        Decimal(str(actual_sl)) - sign_decimal * Decimal(str(stop_slippage_budget_points)) * Decimal(str(point)),
        tick_size,
        digits,
        upward=(direction == "SELL"),
    )
    if (direction == "BUY" and adverse_stop >= entry) or (direction == "SELL" and adverse_stop <= entry):
        return _fill_assessment("uncertain", symbol, direction, reason="actual_sl_not_loss_side_of_fill", api=api, execution_was_partial=is_partial)
    try:
        cost_parts = costs.validate(currency)
        action = _action_for(api, direction)
        gross_result = api.order_calc_profit(action, symbol, volume, entry, adverse_stop)
    except Exception:
        return _fill_assessment("uncertain", symbol, direction, reason="post_fill_valuation_failed", api=api, include_mt5_error=True, execution_was_partial=is_partial)
    if gross_result is None or not _finite(gross_result) or float(gross_result) >= 0:
        return _fill_assessment("uncertain", symbol, direction, reason="post_fill_order_calc_profit_failed_or_not_a_loss", api=api, include_mt5_error=True, execution_was_partial=is_partial)
    round_trip_cost = volume * sum(cost_parts)
    risk_estimate = abs(float(gross_result)) + round_trip_cost
    risk_excess = max(0.0, risk_estimate - float(risk_budget_money))
    aggregate_excess = max(0.0, risk_estimate - float(aggregate_risk_remaining_money))
    tolerance = max(0.01, min(float(risk_budget_money), float(aggregate_risk_remaining_money)) * 1e-6)
    common = {
        "execution_was_partial": is_partial,
        "actual_volume": volume,
        "actual_entry_price": entry,
        "actual_sl": actual_sl,
        "actual_tp": actual_tp,
        "risk_estimate_money": risk_estimate,
        "risk_budget_money": float(risk_budget_money),
        "aggregate_risk_remaining_money": float(aggregate_risk_remaining_money),
        "risk_excess_money": risk_excess,
        "aggregate_excess_money": aggregate_excess,
        "position_ticket": int(getattr(position, "ticket", 0) or 0) or None,
        "account_currency": currency,
        "account_margin_mode": account_margin_mode,
    }
    if risk_excess > tolerance or aggregate_excess > tolerance:
        return _fill_assessment(
            "risk_excess",
            symbol,
            direction,
            reason="post_fill_risk_exceeds_individual_or_aggregate_budget",
            api=api,
            action_required="block exposure-increasing entries, alert, record fill/position/valuation, then follow the separately authorized reduce-or-close procedure",
            **common,
        )
    return FillRiskAssessment(
        status="partial_within_budget" if is_partial else "within_budget",
        symbol=symbol,
        direction=direction,
        block_new_entries=False,
        alert_required=False,
        automatic_close_performed=False,
        action_required="persist actual fill/risk and continue supervision; one-attempt trial lock remains consumed",
        **common,
    )
