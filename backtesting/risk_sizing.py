"""Risk-aware lot sizing helpers for offline backtest research only."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable


class SizingRejected(ValueError):
    """A candidate cannot be sized within its risk or margin budget."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class ConservativeSizingEstimate:
    volume: float
    quote_price: float
    adverse_entry_price: float
    nominal_stop_price: float
    adverse_stop_price: float
    gross_loss_per_lot: float
    round_trip_cost_per_lot: float
    reserved_risk_per_lot: float
    reserved_risk_money: float
    raw_volume: float
    margin_price: float
    margin_requirement: float


def _finite_positive(name: str, value: float, *, allow_zero: bool = False) -> float:
    value = float(value)
    if not math.isfinite(value) or value < 0 or (not allow_zero and value <= 0):
        raise SizingRejected(f"invalid_{name}")
    return value


def _round_volume_down(volume: float, minimum: float, maximum: float, step: float) -> float:
    """Round down on the broker grid, matching the production volume convention."""
    if volume <= 0:
        return 0.0
    capped = min(float(volume), maximum)
    steps = math.floor((capped - minimum) / step + 1e-10)
    decimals = max(0, min(8, len(str(step).split(".")[-1].rstrip("0"))))
    return round(minimum + max(0, steps) * step, decimals)


def estimate_conservative_volume(
    *,
    direction: str,
    quote_price: float,
    stop_price: float,
    equity: float,
    risk_budget_money: float,
    point: float,
    entry_slippage_budget_points: float,
    stop_slippage_budget_points: float,
    volume_min: float,
    volume_max: float,
    volume_step: float,
    commission_per_lot_side: float,
    fee_per_lot_side: float,
    available_margin: float,
    profit_per_lot: Callable[[float, float], float],
    margin_for_volume: Callable[[float, float], float],
    carry_reserve_per_lot: float = 0.0,
    strict: bool = False,
) -> ConservativeSizingEstimate:
    """Size for adverse entry and stop fills, then reserve round-trip costs.

    ``profit_per_lot`` must return account-currency P/L using the supplied
    instrument's tick value, contract and conversion model. The helper does
    not assume a USD quote currency or a fixed pip value.
    """
    direction = str(direction).upper()
    if direction not in {"BUY", "SELL"}:
        raise SizingRejected("invalid_direction")

    quote_price = _finite_positive("quote_price", quote_price)
    stop_price = _finite_positive("stop_price", stop_price)
    equity = _finite_positive("equity", equity)
    risk_budget_money = _finite_positive("risk_budget", risk_budget_money)
    point = _finite_positive("point", point)
    entry_slippage_budget_points = _finite_positive(
        "entry_slippage_budget", entry_slippage_budget_points, allow_zero=True
    )
    stop_slippage_budget_points = _finite_positive(
        "stop_slippage_budget", stop_slippage_budget_points, allow_zero=True
    )
    volume_min = _finite_positive("volume_min", volume_min)
    volume_max = _finite_positive("volume_max", volume_max)
    volume_step = _finite_positive("volume_step", volume_step)
    commission_per_lot_side = _finite_positive(
        "commission_per_lot_side", commission_per_lot_side, allow_zero=True
    )
    fee_per_lot_side = _finite_positive("fee_per_lot_side", fee_per_lot_side, allow_zero=True)
    available_margin = _finite_positive("available_margin", available_margin, allow_zero=True)
    if volume_max < volume_min:
        raise SizingRejected("invalid_volume_limits")

    sign = 1.0 if direction == "BUY" else -1.0
    adverse_entry = quote_price + sign * entry_slippage_budget_points * point
    adverse_stop = stop_price - sign * stop_slippage_budget_points * point
    if adverse_entry <= 0 or adverse_stop <= 0:
        raise SizingRejected("invalid_adverse_price")
    if direction == "BUY" and adverse_stop >= adverse_entry:
        raise SizingRejected("stop_not_loss_side_after_adverse_fill")
    if direction == "SELL" and adverse_stop <= adverse_entry:
        raise SizingRejected("stop_not_loss_side_after_adverse_fill")

    signed_result = float(profit_per_lot(adverse_entry, adverse_stop))
    gross_loss_per_lot = abs(signed_result)
    if not math.isfinite(gross_loss_per_lot) or gross_loss_per_lot <= 0 or (strict and signed_result >= 0):
        raise SizingRejected("invalid_profit_model")
    # Both the entry and eventual exit side are charged once for a round trip.
    carry = _finite_positive("carry_reserve_per_lot", carry_reserve_per_lot, allow_zero=True)
    round_trip_cost = 2.0 * (commission_per_lot_side + fee_per_lot_side) + carry
    reserved_risk_per_lot = gross_loss_per_lot + round_trip_cost
    if not math.isfinite(reserved_risk_per_lot) or reserved_risk_per_lot <= 0:
        raise SizingRejected("invalid_reserved_risk_per_lot")

    raw_volume = risk_budget_money / reserved_risk_per_lot
    volume = _round_volume_down(raw_volume, volume_min, volume_max, volume_step)
    tolerance = 0.0 if strict else max(0.01, risk_budget_money * 1e-6)
    reserved_risk = volume * reserved_risk_per_lot
    if volume < volume_min - 1e-10 or reserved_risk > risk_budget_money + tolerance:
        raise SizingRejected("minimum_volume_exceeds_risk_budget")

    # Use the higher notional entry price to avoid understating EURUSD-style
    # notional margin when a SELL's adverse execution price is lower.
    margin_price = max(quote_price, adverse_entry)
    if strict:
        margins = [(float(margin_for_volume(volume, price)), price) for price in (quote_price, adverse_entry)]
        if any(not math.isfinite(value) or value < 0 for value, _ in margins):
            raise SizingRejected("invalid_margin_model")
        margin, margin_price = max(margins)
    else:
        margin = float(margin_for_volume(volume, margin_price))
    if not math.isfinite(margin) or margin < 0:
        raise SizingRejected("invalid_margin_model")
    if margin > available_margin + tolerance:
        raise SizingRejected("insufficient_free_margin")

    return ConservativeSizingEstimate(
        volume=volume,
        quote_price=quote_price,
        adverse_entry_price=adverse_entry,
        nominal_stop_price=stop_price,
        adverse_stop_price=adverse_stop,
        gross_loss_per_lot=gross_loss_per_lot,
        round_trip_cost_per_lot=round_trip_cost,
        reserved_risk_per_lot=reserved_risk_per_lot,
        reserved_risk_money=reserved_risk,
        raw_volume=raw_volume,
        margin_price=margin_price,
        margin_requirement=margin,
    )


def stop_loss_exposure(
    *,
    direction: str,
    quote_price: float,
    stop_price: float,
    volume: float,
    point: float,
    actual_entry_slippage_points: float,
    actual_stop_slippage_points: float,
    commission_per_lot_side: float,
    fee_per_lot_side: float,
    profit_per_lot: Callable[[float, float], float],
) -> dict:
    """Estimate loss if the initial SL is hit at modeled adverse execution."""
    direction = str(direction).upper()
    if direction not in {"BUY", "SELL"}:
        raise SizingRejected("invalid_direction")
    volume = _finite_positive("volume", volume)
    point = _finite_positive("point", point)
    entry_slip = _finite_positive("actual_entry_slippage", actual_entry_slippage_points, allow_zero=True)
    stop_slip = _finite_positive("actual_stop_slippage", actual_stop_slippage_points, allow_zero=True)
    commission = _finite_positive("commission_per_lot_side", commission_per_lot_side, allow_zero=True)
    fee = _finite_positive("fee_per_lot_side", fee_per_lot_side, allow_zero=True)

    sign = 1.0 if direction == "BUY" else -1.0
    entry = float(quote_price) + sign * entry_slip * point
    stop_fill = float(stop_price) - sign * stop_slip * point
    gross = abs(float(profit_per_lot(entry, stop_fill))) * volume
    costs = 2.0 * (commission + fee) * volume
    if not math.isfinite(gross) or not math.isfinite(costs):
        raise SizingRejected("invalid_stop_exposure")
    return {
        "entry_fill_price": entry,
        "stop_fill_price": stop_fill,
        "gross_stop_loss_money": gross,
        "round_trip_cost_money": costs,
        "total_stop_loss_exposure_money": gross + costs,
    }
