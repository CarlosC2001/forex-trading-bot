"""Production conservative risk sizing and post-fill reconciliation.

The module is inert unless called by order_manager in an explicitly authorized
DEMO flow. It never sends, modifies, or closes orders.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


@dataclass(frozen=True)
class RiskSizingDecision:
    accepted: bool
    reason: str | None = None
    volume: float | None = None
    risk_budget_money: float | None = None
    adverse_risk_money: float | None = None
    margin_required_money: float | None = None
    account_currency: str | None = None
    currency_base: str | None = None
    currency_profit: str | None = None
    currency_margin: str | None = None
    trade_calc_mode: int | None = None
    equity_money: float | None = None
    margin_free_money: float | None = None
    quote_price: float | None = None
    adverse_entry_price: float | None = None
    stop_loss_price: float | None = None
    adverse_stop_price: float | None = None
    point: float | None = None
    tick_size: float | None = None
    tick_value_loss: float | None = None
    tick_value_profit: float | None = None
    contract_size: float | None = None
    volume_min: float | None = None
    volume_max: float | None = None
    volume_step: float | None = None
    spread_price: float | None = None
    costs_per_lot: float | None = None
    swap_reserve_per_lot: float | None = None
    swap_rollovers_covered: int | None = None
    swap_rollover_units_covered: int | None = None
    swap_worst_case_debit_per_rollover: float | None = None
    swap_horizon_hours: float | None = None
    mt5_error: object | None = None

    def record(self):
        return asdict(self)


@dataclass(frozen=True)
class FillRiskAssessment:
    status: str
    reason: str | None = None
    volume: float | None = None
    entry_price: float | None = None
    sl: float | None = None
    tp: float | None = None
    risk_estimate_money: float | None = None
    risk_budget_money: float | None = None
    aggregate_risk_remaining_money: float | None = None
    risk_excess_money: float | None = None
    aggregate_excess_money: float | None = None
    account_currency: str | None = None
    margin_mode: int | None = None
    position_ticket: int | None = None
    swap_reserve_per_lot: float | None = None
    swap_rollovers_covered: int | None = None
    swap_rollover_units_covered: int | None = None
    swap_worst_case_debit_per_rollover: float | None = None
    swap_horizon_hours: float | None = None
    partial: bool = False
    block_new_entries: bool = True

    def record(self):
        return asdict(self)


def _finite(value):
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError, OverflowError):
        return False


def _error(api):
    try:
        value = api.last_error()
        return list(value) if isinstance(value, tuple) else value
    except Exception:
        return None


def _decision(reason, api=None, **fields):
    if api is not None and reason and (
        reason.startswith("mt5_") or reason.startswith("order_calc_")
    ):
        fields.setdefault("mt5_error", _error(api))
    return RiskSizingDecision(False, reason=reason, **fields)


def _round_price(price, tick_size, digits, upward):
    rounding = ROUND_CEILING if upward else ROUND_FLOOR
    quotient = Decimal(str(price)) / Decimal(str(tick_size))
    units = quotient.to_integral_value(rounding=rounding)
    return round(float(units * Decimal(str(tick_size))), int(digits))


def _floor_volume(raw, minimum, maximum, step):
    if raw < minimum:
        return 0.0
    capped = min(raw, maximum)
    min_d, step_d = Decimal(str(minimum)), Decimal(str(step))
    n = ((Decimal(str(capped)) - min_d) / step_d).to_integral_value(rounding=ROUND_FLOOR)
    places = max(0, -step_d.normalize().as_tuple().exponent)
    return round(float(min_d + max(0, int(n)) * step_d), min(10, places))


def count_scheduled_rollovers(
    start_utc,
    end_utc,
    *,
    timezone_name,
    rollover_hour,
    rollover_minute,
    weekdays,
    triple_weekday,
):
    """Count broker-calendar rollover events in (start, end], including DST.

    `weighted_units` counts a triple rollover as three normal rollover units.
    Calendar events are an estimate of scheduled charging points; the broker's
    reported position.swap remains authoritative for the money actually posted.
    """
    if (not isinstance(start_utc, datetime) or not isinstance(end_utc, datetime)
            or start_utc.tzinfo is None or end_utc.tzinfo is None
            or start_utc.utcoffset() is None or end_utc.utcoffset() is None):
        raise ValueError("aware_rollover_timestamps_required")
    start_utc = start_utc.astimezone(timezone.utc)
    end_utc = end_utc.astimezone(timezone.utc)
    if end_utc < start_utc:
        raise ValueError("rollover_interval_reversed")
    if (isinstance(rollover_hour, bool) or not isinstance(rollover_hour, int)
            or rollover_hour < 0 or rollover_hour > 23
            or isinstance(rollover_minute, bool) or not isinstance(rollover_minute, int)
            or rollover_minute < 0 or rollover_minute > 59):
        raise ValueError("invalid_rollover_clock")
    if not isinstance(weekdays, (tuple, list, set)) or not weekdays:
        raise ValueError("invalid_rollover_weekdays")
    normalized_days = []
    for weekday in weekdays:
        if isinstance(weekday, bool) or not isinstance(weekday, int) or weekday < 0 or weekday > 6:
            raise ValueError("invalid_rollover_weekdays")
        normalized_days.append(weekday)
    if len(set(normalized_days)) != len(normalized_days):
        raise ValueError("invalid_rollover_weekdays")
    if (isinstance(triple_weekday, bool) or not isinstance(triple_weekday, int)
            or triple_weekday not in normalized_days):
        raise ValueError("invalid_triple_rollover_weekday")
    try:
        local_zone = ZoneInfo(str(timezone_name))
    except (ZoneInfoNotFoundError, TypeError, ValueError) as exc:
        raise ValueError("invalid_rollover_timezone") from exc

    first_day = start_utc.astimezone(local_zone).date() - timedelta(days=1)
    last_day = end_utc.astimezone(local_zone).date() + timedelta(days=1)
    span_days = (last_day - first_day).days
    if span_days > 36600:
        raise ValueError("rollover_interval_too_large")
    events = []
    for offset in range(span_days + 1):
        rollover_date = first_day + timedelta(days=offset)
        if rollover_date.weekday() not in normalized_days:
            continue
        local_rollover = datetime.combine(
            rollover_date,
            time(rollover_hour, rollover_minute),
            tzinfo=local_zone,
        )
        event_utc = local_rollover.astimezone(timezone.utc)
        if start_utc < event_utc <= end_utc:
            weight = 3 if rollover_date.weekday() == triple_weekday else 1
            events.append({
                "time_utc": event_utc.isoformat(),
                "weekday": rollover_date.weekday(),
                "weight": weight,
            })
    return {
        "event_count": len(events),
        "weighted_units": sum(event["weight"] for event in events),
        "events": events,
    }


def value_swap_in_account_currency(
    api,
    *,
    symbol,
    direction,
    raw_value,
    swap_mode,
    account_currency,
    reference_price=None,
    point=None,
    swap_currency=None,
    currency_converter=None,
    reference_volume=1.0,
):
    """Value one signed MT5 swap quote in account currency or fail closed.

    Point-mode values are priced through MT5's own order_calc_profit. Monetary
    modes in another currency require an explicit current conversion callback.
    Unsupported interest/reopen modes are rejected rather than approximated.
    """
    mode = str(swap_mode).strip().lower()
    direction = str(direction).upper()
    if direction not in ("BUY", "SELL") or not _finite(raw_value):
        raise ValueError("invalid_swap_value_input")
    value = float(raw_value)
    account_currency = str(account_currency or "").strip().upper()
    if not account_currency:
        raise ValueError("swap_account_currency_required")
    if mode in {"disabled", "symbol_swap_mode_disabled"}:
        return 0.0
    if mode in {"points", "symbol_swap_mode_points"}:
        if not _finite(reference_price) or float(reference_price) <= 0 or not _finite(point) or float(point) <= 0:
            raise ValueError("swap_point_valuation_inputs_required")
        if not _finite(reference_volume) or float(reference_volume) <= 0:
            raise ValueError("swap_point_valuation_volume_invalid")
        action = getattr(api, "ORDER_TYPE_BUY" if direction == "BUY" else "ORDER_TYPE_SELL", None)
        if action is None:
            raise ValueError("swap_order_type_unavailable")
        signed_price_move = (1.0 if direction == "BUY" else -1.0) * value * float(point)
        valued = api.order_calc_profit(
            action, symbol, float(reference_volume), float(reference_price), float(reference_price) + signed_price_move
        )
        if valued is None or not _finite(valued):
            raise ValueError("swap_point_valuation_unavailable")
        return float(valued) / float(reference_volume)
    currency_modes = {
        "currency_deposit": "account",
        "currency_symbol": "symbol",
        "currency_margin": "margin",
        "currency_profit": "profit",
        "symbol_swap_mode_currency_deposit": "account",
        "symbol_swap_mode_currency_symbol": "symbol",
        "symbol_swap_mode_currency_margin": "margin",
        "symbol_swap_mode_currency_profit": "profit",
    }
    if mode not in currency_modes:
        raise ValueError("unsupported_swap_calculation_mode")
    source_currency = account_currency if currency_modes[mode] == "account" else str(swap_currency or "").strip().upper()
    if not source_currency:
        raise ValueError("swap_source_currency_required")
    if source_currency == account_currency:
        return value
    if not callable(currency_converter):
        raise ValueError("swap_currency_conversion_unavailable")
    conversion = currency_converter(value, source_currency, account_currency)
    if not isinstance(conversion, dict):
        raise ValueError("swap_currency_conversion_invalid")
    if (str(conversion.get("from_currency", "")).upper() != source_currency
            or str(conversion.get("to_currency", "")).upper() != account_currency
            or not str(conversion.get("source", "")).strip()
            or str(conversion.get("rate_side", "")).lower() != ("ask" if value < 0 else "bid")):
        raise ValueError("swap_currency_conversion_invalid")
    try:
        conversion_as_of = datetime.fromisoformat(
            str(conversion.get("as_of_utc", "")).replace("Z", "+00:00")
        )
    except ValueError as exc:
        raise ValueError("swap_currency_conversion_timestamp_invalid") from exc
    if conversion_as_of.tzinfo is None or conversion_as_of.utcoffset() is None:
        raise ValueError("swap_currency_conversion_timestamp_invalid")
    age = (datetime.now(timezone.utc) - conversion_as_of.astimezone(timezone.utc)).total_seconds()
    if age < 0 or age > 24 * 60 * 60:
        raise ValueError("swap_currency_conversion_stale")
    converted = conversion.get("amount")
    if converted is None or not _finite(converted):
        raise ValueError("swap_currency_conversion_invalid")
    return float(converted)


def swap_debit_only(signed_swap_value):
    """Return a debit reserve amount; positive swap credits never lower risk."""
    if not _finite(signed_swap_value):
        raise ValueError("invalid_swap_value")
    return max(0.0, -float(signed_swap_value))


def swap_reserve_details(costs, account_currency, direction):
    """Validate the directional reserve, horizon and source metadata."""
    direction = str(direction).upper()
    if not isinstance(costs, dict):
        raise ValueError("explicit_cost_configuration_required")
    currency = str(costs.get("currency", "")).strip().upper()
    if not currency or currency != account_currency.upper():
        raise ValueError("cost_currency_must_match_account_currency")
    reserves = costs.get("swap_reserve_by_direction")
    debit_rates = costs.get("swap_worst_case_debit_per_rollover_by_direction")
    reserve = reserves.get(direction) if isinstance(reserves, dict) else None
    debit_per_rollover = debit_rates.get(direction) if isinstance(debit_rates, dict) else None
    swap_currency = str(costs.get("swap_currency", "")).strip().upper()
    rollovers = costs.get("swap_rollovers_covered")
    rollover_units = costs.get("swap_rollover_units_covered")
    horizon = costs.get("swap_horizon_hours")
    source = str(costs.get("swap_reserve_source", "")).strip()
    as_of = str(costs.get("swap_reserve_as_of_utc", "")).strip()
    triple_included = costs.get("swap_triple_rollover_included") is True
    rollover_timezone = str(costs.get("swap_rollover_timezone", "")).strip()
    rollover_hour = costs.get("swap_rollover_hour")
    rollover_minute = costs.get("swap_rollover_minute")
    rollover_weekdays = costs.get("swap_rollover_weekdays")
    triple_weekday = costs.get("swap_triple_rollover_weekday")
    if (direction not in ("BUY", "SELL") or swap_currency != currency
            or reserve is None or not _finite(reserve) or float(reserve) <= 0
            or debit_per_rollover is None or not _finite(debit_per_rollover) or float(debit_per_rollover) <= 0
            or isinstance(rollovers, bool) or not isinstance(rollovers, int) or rollovers <= 0
            or isinstance(rollover_units, bool) or not isinstance(rollover_units, int) or rollover_units <= 0
            or horizon is None or not _finite(horizon) or float(horizon) <= 0
            or not source or not as_of or not triple_included
            or not rollover_timezone):
        raise ValueError("explicit_directional_swap_reserve_required")
    # Opening just before a rollover can add one more rollover than floor(H/24).
    minimum_rollovers = math.floor(float(horizon) / 24.0) + 1
    if rollovers < minimum_rollovers:
        raise ValueError("swap_reserve_rollover_coverage_insufficient")
    # The reserve uses normal-rollover cost units; each configured triple event
    # counts as 3 units. This bound covers a triple event plus every calendar
    # day event possible within the declared horizon, including DST transitions.
    minimum_rollover_units = minimum_rollovers + 2 * math.ceil(float(horizon) / 167.0)
    if rollover_units < minimum_rollover_units:
        raise ValueError("swap_reserve_triple_rollover_coverage_insufficient")
    if float(reserve) + 1e-12 < float(debit_per_rollover) * rollover_units:
        raise ValueError("swap_reserve_amount_below_declared_rollover_cost")
    # Validate the broker calendar now so an invalid or unavailable schedule
    # cannot silently omit rollover events during position supervision.
    count_scheduled_rollovers(
        datetime.now(timezone.utc),
        datetime.now(timezone.utc) + timedelta(hours=1),
        timezone_name=rollover_timezone,
        rollover_hour=rollover_hour,
        rollover_minute=rollover_minute,
        weekdays=rollover_weekdays,
        triple_weekday=triple_weekday,
    )
    try:
        parsed_as_of = datetime.fromisoformat(as_of.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("invalid_swap_reserve_timestamp") from exc
    if parsed_as_of.tzinfo is None or parsed_as_of.utcoffset() is None:
        raise ValueError("invalid_swap_reserve_timestamp")
    age_seconds = (datetime.now(timezone.utc) - parsed_as_of.astimezone(timezone.utc)).total_seconds()
    if age_seconds < 0 or age_seconds > 24 * 60 * 60:
        raise ValueError("stale_swap_reserve")
    return {
        "direction": direction,
        "currency": currency,
        "reserve_per_lot": float(reserve),
        "rollovers_covered": rollovers,
        "rollover_units_covered": rollover_units,
        "worst_case_debit_per_rollover": float(debit_per_rollover),
        "horizon_hours": float(horizon),
        "source": source,
        "as_of_utc": parsed_as_of.astimezone(timezone.utc).isoformat(),
        "rollover_timezone": rollover_timezone,
        "rollover_hour": rollover_hour,
        "rollover_minute": rollover_minute,
        "rollover_weekdays": tuple(rollover_weekdays),
        "triple_rollover_weekday": triple_weekday,
    }


def estimate_costs_per_lot(costs, account_currency, direction):
    """Return explicit per-lot fees plus the directional swap reserve."""
    if not isinstance(costs, dict):
        raise ValueError("explicit_cost_configuration_required")
    currency = str(costs.get("currency", "")).strip().upper()
    if not currency or currency != account_currency.upper():
        raise ValueError("cost_currency_must_match_account_currency")
    names = (
        "commission_entry_per_lot",
        "commission_exit_per_lot",
        "fee_entry_per_lot",
        "fee_exit_per_lot",
    )
    values = [costs.get(name) for name in names]
    if any(value is None or not _finite(value) or float(value) < 0 for value in values):
        raise ValueError("explicit_commission_and_fee_estimates_required")
    execution_source = str(costs.get("execution_cost_source", "")).strip()
    execution_as_of = str(costs.get("execution_cost_as_of_utc", "")).strip()
    try:
        parsed_execution_as_of = datetime.fromisoformat(execution_as_of.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("execution_cost_source_timestamp_invalid") from exc
    if (not execution_source or parsed_execution_as_of.tzinfo is None
            or parsed_execution_as_of.utcoffset() is None):
        raise ValueError("execution_cost_source_timestamp_invalid")
    execution_age = (datetime.now(timezone.utc) - parsed_execution_as_of.astimezone(timezone.utc)).total_seconds()
    if execution_age < 0 or execution_age > 90 * 24 * 60 * 60:
        raise ValueError("execution_cost_source_stale")
    swap = swap_reserve_details(costs, currency, direction)
    return sum(float(value) for value in values) + swap["reserve_per_lot"]


_cost_values = estimate_costs_per_lot


def size_order_conservatively(
    api,
    *,
    symbol,
    direction,
    bid,
    ask,
    stop_loss,
    equity,
    aggregate_risk_remaining_money,
    margin_free_money,
    risk_percent,
    entry_slippage_points,
    stop_slippage_points,
    costs,
    symbol_volume_remaining=None,
    volume_cap=None,
):
    """Size using MT5 cash valuation and adverse entry/stop assumptions."""
    direction = str(direction).upper()
    if direction not in ("BUY", "SELL"):
        return _decision("invalid_direction")
    try:
        numeric = (bid, ask, stop_loss, equity, aggregate_risk_remaining_money, margin_free_money,
                   risk_percent, entry_slippage_points, stop_slippage_points)
        if not all(_finite(value) for value in numeric):
            return _decision("invalid_quote_or_budget")
        bid, ask, stop_loss = float(bid), float(ask), float(stop_loss)
        equity, margin_free_money = float(equity), float(margin_free_money)
        aggregate_remaining = float(aggregate_risk_remaining_money)
        if bid <= 0 or ask < bid or stop_loss <= 0 or equity <= 0 or margin_free_money < 0:
            return _decision("invalid_quote_or_budget")
        if aggregate_remaining <= 0:
            return _decision("aggregate_risk_exhausted")
        if risk_percent <= 0 or entry_slippage_points < 0 or stop_slippage_points < 0:
            return _decision("invalid_risk_or_slippage_budget")

        try:
            info = api.symbol_info(symbol)
            account = api.account_info()
        except Exception:
            return _decision("mt5_symbol_or_account_query_failed", api)
        if info is None or account is None:
            return _decision("mt5_symbol_or_account_query_failed", api)
        currency = str(getattr(account, "currency", "") or "").strip()
        account_equity = getattr(account, "equity", None)
        account_margin = getattr(account, "margin_free", None)
        if not currency or not _finite(account_equity) or float(account_equity) <= 0:
            return _decision("account_currency_or_equity_unavailable")
        if not _finite(account_margin) or float(account_margin) < 0:
            return _decision("account_free_margin_unavailable")
        equity = min(equity, float(account_equity))
        margin_free_money = min(margin_free_money, float(account_margin))

        constants = {
            "disabled": getattr(api, "SYMBOL_TRADE_MODE_DISABLED", object()),
            "long": getattr(api, "SYMBOL_TRADE_MODE_LONGONLY", object()),
            "short": getattr(api, "SYMBOL_TRADE_MODE_SHORTONLY", object()),
            "close": getattr(api, "SYMBOL_TRADE_MODE_CLOSEONLY", object()),
            "full": getattr(api, "SYMBOL_TRADE_MODE_FULL", object()),
        }
        trade_mode = getattr(info, "trade_mode", None)
        if trade_mode in (constants["disabled"], constants["close"]):
            return _decision("symbol_trade_mode_rejects_direction", account_currency=currency)
        if trade_mode == constants["long"] and direction != "BUY":
            return _decision("symbol_trade_mode_rejects_direction", account_currency=currency)
        if trade_mode == constants["short"] and direction != "SELL":
            return _decision("symbol_trade_mode_rejects_direction", account_currency=currency)
        if trade_mode not in (constants["full"], constants["long"], constants["short"]):
            return _decision("symbol_trade_mode_unknown", account_currency=currency)

        point = float(info.point)
        tick_size = float(info.trade_tick_size)
        digits = int(info.digits)
        contract_size = float(info.trade_contract_size)
        volume_min = float(info.volume_min)
        volume_max = float(info.volume_max)
        volume_step = float(info.volume_step)
        tick_value_loss = getattr(info, "trade_tick_value_loss", None)
        tick_value_profit = getattr(info, "trade_tick_value_profit", None)
        tick_value_loss = None if tick_value_loss is None else float(tick_value_loss)
        tick_value_profit = None if tick_value_profit is None else float(tick_value_profit)
        if (not all(_finite(v) and float(v) > 0 for v in
                    (point, tick_size, contract_size, volume_min, volume_max, volume_step))
                or volume_max < volume_min or digits < 0 or digits > 12):
            return _decision("symbol_specification_invalid", account_currency=currency)
        for value in (tick_value_loss, tick_value_profit):
            if value is not None and (not _finite(value) or float(value) < 0):
                return _decision("symbol_tick_value_invalid", account_currency=currency)

        volume_limit = float(getattr(info, "volume_limit", 0.0) or 0.0)
        if not _finite(volume_limit) or volume_limit < 0:
            return _decision("symbol_volume_limit_invalid", account_currency=currency)
        if volume_limit > 0 and symbol_volume_remaining is None:
            return _decision("symbol_volume_remaining_unknown", account_currency=currency)
        maximum = min(volume_max, volume_limit, float(symbol_volume_remaining)) if volume_limit > 0 else volume_max
        if volume_cap is not None:
            if not _finite(volume_cap) or float(volume_cap) <= 0:
                return _decision("invalid_volume_cap")
            maximum = min(maximum, float(volume_cap))

        if direction == "BUY" and stop_loss >= bid:
            return _decision("buy_stop_not_below_bid", account_currency=currency)
        if direction == "SELL" and stop_loss <= ask:
            return _decision("sell_stop_not_above_ask", account_currency=currency)
        min_distance = max(
            float(getattr(info, "trade_stops_level", 0) or 0),
            float(getattr(info, "trade_freeze_level", 0) or 0),
        ) * point
        min_distance = max(min_distance, tick_size)
        if ((direction == "BUY" and bid - stop_loss + 1e-12 < min_distance)
                or (direction == "SELL" and stop_loss - ask + 1e-12 < min_distance)):
            return _decision("stop_inside_broker_distance", account_currency=currency)

        swap = swap_reserve_details(costs, currency, direction)
        total_cost = estimate_costs_per_lot(costs, currency, direction)
        action = api.ORDER_TYPE_BUY if direction == "BUY" else api.ORDER_TYPE_SELL
        quote = ask if direction == "BUY" else bid
        sign = Decimal("1") if direction == "BUY" else Decimal("-1")
        adverse_entry = _round_price(
            Decimal(str(quote)) + sign * Decimal(str(entry_slippage_points)) * Decimal(str(point)),
            tick_size, digits, upward=(direction == "BUY"),
        )
        adverse_stop = _round_price(
            Decimal(str(stop_loss)) - sign * Decimal(str(stop_slippage_points)) * Decimal(str(point)),
            tick_size, digits, upward=(direction == "SELL"),
        )
        if adverse_entry <= 0 or adverse_stop <= 0 or (
            direction == "BUY" and adverse_stop >= adverse_entry
        ) or (direction == "SELL" and adverse_stop <= adverse_entry):
            return _decision("invalid_adverse_prices", account_currency=currency)

        risk_budget = min(equity * float(risk_percent) / 100.0, aggregate_remaining)
        if risk_budget <= 0:
            return _decision("risk_budget_exhausted", account_currency=currency)
        try:
            one_lot_result = api.order_calc_profit(action, symbol, 1.0, adverse_entry, adverse_stop)
        except Exception:
            return _decision("order_calc_profit_exception", api, account_currency=currency)
        if one_lot_result is None:
            return _decision("order_calc_profit_unavailable", api, account_currency=currency)
        if not _finite(one_lot_result) or float(one_lot_result) >= 0:
            return _decision("order_calc_profit_invalid_loss", account_currency=currency)
        per_lot = abs(float(one_lot_result)) + total_cost
        if not _finite(per_lot) or per_lot <= 0:
            return _decision("risk_cost_model_invalid", account_currency=currency)
        volume = _floor_volume(risk_budget / per_lot, volume_min, maximum, volume_step)
        if volume < volume_min - 1e-10 or volume <= 0:
            return _decision("minimum_volume_exceeds_risk_budget", account_currency=currency,
                             risk_budget_money=risk_budget)
        tolerance = max(0.01, risk_budget * 1e-6)
        for _ in range(256):
            try:
                loss = api.order_calc_profit(action, symbol, volume, adverse_entry, adverse_stop)
            except Exception:
                return _decision("order_calc_profit_candidate_exception", api, account_currency=currency)
            if loss is None:
                return _decision("order_calc_profit_candidate_unavailable", api, account_currency=currency)
            if not _finite(loss) or float(loss) >= 0:
                return _decision("order_calc_profit_candidate_invalid", account_currency=currency)
            adverse_risk = abs(float(loss)) + volume * total_cost
            if adverse_risk <= risk_budget + tolerance:
                break
            volume = _floor_volume(volume - volume_step, volume_min, maximum, volume_step)
            if volume < volume_min - 1e-10:
                return _decision("minimum_volume_exceeds_risk_budget", account_currency=currency,
                                 risk_budget_money=risk_budget)
        else:
            return _decision("order_calc_profit_volume_search_exhausted", account_currency=currency)

        margins = []
        for price in (quote, adverse_entry):
            try:
                margin = api.order_calc_margin(action, symbol, volume, price)
            except Exception:
                return _decision("order_calc_margin_exception", api, account_currency=currency)
            if margin is None:
                return _decision("order_calc_margin_unavailable", api, account_currency=currency)
            if not _finite(margin) or float(margin) < 0:
                return _decision("order_calc_margin_invalid", account_currency=currency)
            margins.append(float(margin))
        margin_required = max(margins)
        if margin_required > margin_free_money + tolerance:
            return _decision("insufficient_free_margin", account_currency=currency,
                             risk_budget_money=risk_budget, adverse_risk_money=adverse_risk,
                             margin_required_money=margin_required, margin_free_money=margin_free_money)
        return RiskSizingDecision(
            True, volume=volume, risk_budget_money=risk_budget,
            adverse_risk_money=adverse_risk, margin_required_money=margin_required,
            account_currency=currency, equity_money=equity, margin_free_money=margin_free_money,
            currency_base=getattr(info, "currency_base", None),
            currency_profit=getattr(info, "currency_profit", None),
            currency_margin=getattr(info, "currency_margin", None),
            trade_calc_mode=getattr(info, "trade_calc_mode", None),
            quote_price=quote, adverse_entry_price=adverse_entry,
            stop_loss_price=stop_loss, adverse_stop_price=adverse_stop,
            point=point, tick_size=tick_size, tick_value_loss=tick_value_loss,
            tick_value_profit=tick_value_profit, contract_size=contract_size,
            volume_min=volume_min, volume_max=maximum, volume_step=volume_step,
            spread_price=ask - bid, costs_per_lot=total_cost,
            swap_reserve_per_lot=swap["reserve_per_lot"],
            swap_rollovers_covered=swap["rollovers_covered"],
            swap_rollover_units_covered=swap["rollover_units_covered"],
            swap_worst_case_debit_per_rollover=swap["worst_case_debit_per_rollover"],
            swap_horizon_hours=swap["horizon_hours"],
        )
    except (AttributeError, TypeError, ValueError, OverflowError) as exc:
        return _decision(f"invalid_or_unavailable_risk_input:{exc}")


def reconcile_order_fill(
    api,
    *,
    symbol,
    direction,
    order_result,
    requested_volume,
    requested_sl,
    requested_tp,
    risk_budget_money,
    aggregate_risk_remaining_money,
    stop_slippage_points,
    costs,
    bot_magic,
    preexisting_same_symbol_positions=0,
):
    """Read-only reconciliation; any uncertainty remains blocked and locked by caller."""
    direction = str(direction).upper()
    done = getattr(api, "TRADE_RETCODE_DONE", object())
    partial_code = getattr(api, "TRADE_RETCODE_DONE_PARTIAL", object())
    retcode = getattr(order_result, "retcode", None) if order_result is not None else None
    partial = retcode == partial_code
    if direction not in ("BUY", "SELL") or retcode not in (done, partial_code):
        return FillRiskAssessment("uncertain", reason="execution_response_uncertain", partial=partial)
    try:
        positions = api.positions_get(symbol=symbol)
        orders = api.orders_get()
        account = api.account_info()
    except Exception:
        return FillRiskAssessment("uncertain", reason="post_fill_mt5_query_exception", partial=partial)
    if positions is None or orders is None or account is None:
        return FillRiskAssessment("uncertain", reason="post_fill_positions_or_orders_query_failed", partial=partial)
    if preexisting_same_symbol_positions != 0:
        return FillRiskAssessment("uncertain", reason="preexisting_symbol_position_invalidates_fill_attribution", partial=partial)

    if direction not in ("BUY", "SELL"):
        return FillRiskAssessment("uncertain", reason="invalid_direction", partial=partial)
    expected_type = getattr(api, "POSITION_TYPE_BUY", object()) if direction == "BUY" else getattr(api, "POSITION_TYPE_SELL", object())
    candidates = [p for p in positions if getattr(p, "magic", None) == bot_magic and getattr(p, "type", None) == expected_type]
    order_id = int(getattr(order_result, "order", 0) or 0)
    result_ids = {order_id, int(getattr(order_result, "position", 0) or 0)} - {0}
    exact = [p for p in candidates if int(getattr(p, "ticket", 0) or 0) in result_ids
             or int(getattr(p, "identifier", 0) or 0) in result_ids]
    if len(exact) == 1:
        candidates = exact
    margin_mode = getattr(account, "margin_mode", None)
    hedging_mode = getattr(api, "ACCOUNT_MARGIN_MODE_RETAIL_HEDGING", object())
    netting_modes = {
        getattr(api, "ACCOUNT_MARGIN_MODE_RETAIL_NETTING", object()),
        getattr(api, "ACCOUNT_MARGIN_MODE_EXCHANGE", object()),
    }
    if margin_mode not in netting_modes | {hedging_mode}:
        return FillRiskAssessment("uncertain", reason="account_margin_mode_unknown", partial=partial)
    if margin_mode in netting_modes and len(exact) != 1:
        return FillRiskAssessment("uncertain", reason="netting_position_identifier_not_reconciled", partial=partial)
    if len(candidates) != 1:
        return FillRiskAssessment("uncertain", reason="position_not_identified_uniquely", partial=partial)
    if order_id and any(int(getattr(o, "ticket", 0) or 0) == order_id for o in orders):
        return FillRiskAssessment("uncertain", reason="active_remainder_order_after_fill", partial=partial)

    position = candidates[0]
    try:
        info = api.symbol_info(symbol)
        if info is None:
            return FillRiskAssessment("uncertain", reason="post_fill_symbol_or_account_unavailable", partial=partial)
        currency = str(getattr(account, "currency", "") or "").strip()
        volume = float(position.volume)
        result_volume = float(getattr(order_result, "volume", 0) or 0)
        entry = float(position.price_open)
        sl = float(getattr(position, "sl", 0) or 0)
        tp = float(getattr(position, "tp", 0) or 0)
        step = float(info.volume_step)
        tick_size = float(info.trade_tick_size)
        point = float(info.point)
        digits = int(info.digits)
        if (not currency or not all(_finite(v) for v in
                                   (volume, result_volume, entry, sl, tp, step, tick_size, point))
                or min(volume, entry, step, tick_size, point) <= 0):
            return FillRiskAssessment("uncertain", reason="post_fill_fields_invalid", partial=partial)
        volume_tolerance = max(step * 0.5, 1e-10)
        if (result_volume <= 0 or not _finite(requested_volume) or float(requested_volume) <= 0
                or result_volume > float(requested_volume) + volume_tolerance
                or abs(volume - result_volume) > volume_tolerance):
            return FillRiskAssessment("uncertain", reason="fill_volume_does_not_reconcile", partial=partial,
                                      volume=volume, entry_price=entry, position_ticket=int(position.ticket))
        tolerance = max(tick_size * 0.5, 10 ** (-digits) * 0.5) + 1e-12
        if sl <= 0 or tp <= 0 or abs(sl - float(requested_sl)) > tolerance or abs(tp - float(requested_tp)) > tolerance:
            return FillRiskAssessment("protection_unconfirmed", reason="broker_sl_tp_not_confirmed",
                                      volume=volume, entry_price=entry, sl=sl or None, tp=tp or None,
                                      position_ticket=int(position.ticket), account_currency=currency, partial=partial)
        swap = swap_reserve_details(costs, currency, direction)
        total_cost = estimate_costs_per_lot(costs, currency, direction)
        sign = Decimal("1") if direction == "BUY" else Decimal("-1")
        adverse_stop = _round_price(
            Decimal(str(sl)) - sign * Decimal(str(stop_slippage_points)) * Decimal(str(point)),
            tick_size, digits, upward=(direction == "SELL"),
        )
        if (direction == "BUY" and adverse_stop >= entry) or (direction == "SELL" and adverse_stop <= entry):
            return FillRiskAssessment("uncertain", reason="actual_stop_not_loss_side", volume=volume,
                                      entry_price=entry, sl=sl, tp=tp, position_ticket=int(position.ticket), partial=partial)
        action = api.ORDER_TYPE_BUY if direction == "BUY" else api.ORDER_TYPE_SELL
        try:
            loss = api.order_calc_profit(action, symbol, volume, entry, adverse_stop)
        except Exception:
            return FillRiskAssessment("uncertain", reason="post_fill_order_calc_profit_exception", volume=volume,
                                      entry_price=entry, sl=sl, tp=tp, position_ticket=int(position.ticket), partial=partial)
        if loss is None or not _finite(loss) or float(loss) >= 0:
            return FillRiskAssessment("uncertain", reason="post_fill_order_calc_profit_unavailable", volume=volume,
                                      entry_price=entry, sl=sl, tp=tp, position_ticket=int(position.ticket), partial=partial)
        risk = abs(float(loss)) + volume * total_cost
        risk_excess = max(0.0, risk - float(risk_budget_money))
        aggregate_excess = max(0.0, risk - float(aggregate_risk_remaining_money))
        within = risk_excess <= max(0.01, risk_budget_money * 1e-6) and aggregate_excess <= max(0.01, aggregate_risk_remaining_money * 1e-6)
        return FillRiskAssessment(
            "partial_within_budget" if within and partial else "within_budget" if within else "risk_excess",
            reason=None if within else "post_fill_risk_exceeds_budget",
            volume=volume, entry_price=entry, sl=sl, tp=tp, risk_estimate_money=risk,
            risk_budget_money=float(risk_budget_money),
            aggregate_risk_remaining_money=float(aggregate_risk_remaining_money),
            risk_excess_money=risk_excess, aggregate_excess_money=aggregate_excess,
            account_currency=currency, margin_mode=getattr(account, "margin_mode", None),
            position_ticket=int(position.ticket),
            swap_reserve_per_lot=swap["reserve_per_lot"],
            swap_rollovers_covered=swap["rollovers_covered"],
            swap_rollover_units_covered=swap["rollover_units_covered"],
            swap_worst_case_debit_per_rollover=swap["worst_case_debit_per_rollover"],
            swap_horizon_hours=swap["horizon_hours"],
            partial=partial, block_new_entries=not within,
        )
    except (AttributeError, TypeError, ValueError, OverflowError) as exc:
        return FillRiskAssessment("uncertain", reason=f"post_fill_invalid_or_unavailable:{exc}", partial=partial)
