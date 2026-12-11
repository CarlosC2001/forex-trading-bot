"""Gather current broker valuation inputs without an entry or policy decision."""

import json
import time

from backtesting.diagnostics import tarea54_readonly as probe
from backtesting.diagnostics import tarea60_shadow_readonly as shadow
from backtesting.diagnostics.tarea58_missing_readonly import _reference_epoch, capture_missing_quotes
from backtesting.diagnostics.tarea61_shadow_watch import fresh_reference
from conservative_risk import swap_debit_only, value_swap_in_account_currency


def inspect_symbol(api, symbol, ntp, *, compare_100_ticks=True):
    info = api.symbol_info(symbol)
    report = {"symbol": symbol, "authorizes_order": False, "horizon_hours_under_study": 12}
    if info is None or getattr(info, "name", None) != symbol:
        return dict(report, status="symbol_unavailable", api_error=probe._error_code(api))
    report["specification"] = probe._fields(info, probe.SPEC_FIELDS)
    report["specification_observed_utc"] = probe._iso(_reference_epoch(ntp, time.monotonic))
    if not info.select:
        return dict(report, status="symbol_not_selected")
    quotes = capture_missing_quotes(api, symbol, ntp)
    if quotes["status"] != "advancing_and_offset_observed":
        return dict(report, status=quotes["status"], quote=quotes)
    sample = quotes["samples"][-1]
    report["quote"] = sample
    report["status"] = "snapshot_only_no_policy_or_fee_confirmation"
    report["pending"] = ["additional_execution_fees", "adverse_slippage_evidence",
                         "effective_rollover_calendar", "directional_adverse_swap_bound", "holding_policy"]
    report["calculations"] = {}
    if any(not probe._number(v) or v <= 0 for v in (info.volume_min, info.trade_tick_size, info.point)):
        return dict(report, status="invalid_valuation_specification")
    quote = sample["original"]
    for direction, action, price, sign, raw in (
        ("BUY", api.ORDER_TYPE_BUY, quote["ask"], 1, info.swap_long),
        ("SELL", api.ORDER_TYPE_SELL, quote["bid"], -1, info.swap_short),
    ):
        margin = api.order_calc_margin(action, symbol, info.volume_min, price)
        margin_error = probe._error_code(api) if margin is None else None
        entry = {"minimum_lot": info.volume_min, "reference_price": price,
                 "margin_usd": margin if probe._number(margin) and margin >= 0 else None,
                 "margin_error": margin_error, "swap_rate_raw": probe._scalar(raw), "swap_mode": info.swap_mode}
        if compare_100_ticks:
            move_price = round(price - sign * 100 * info.trade_tick_size, info.digits)
            comparison = api.order_calc_profit(action, symbol, info.volume_min, price, move_price)
            entry.update(hypothetical_100_tick_price=move_price,
                         hypothetical_100_tick_loss_usd=-comparison if probe._number(comparison) and comparison < 0 else None,
                         profit_error=probe._error_code(api) if comparison is None else None)
        report["calculations"][direction] = entry
        try:
            if info.swap_mode != 1:
                raise ValueError("swap_snapshot_requires_points_mode")
            signed = value_swap_in_account_currency(
                api, symbol=symbol, direction=direction, raw_value=raw, swap_mode="points",
                account_currency="USD", reference_price=price, point=info.point,
            )
            debit = swap_debit_only(signed)
            entry.update(signed_swap_per_lot_usd=signed, normal_debit_at_minimum_usd=debit * info.volume_min,
                         three_units_at_minimum_usd=3 * debit * info.volume_min)
        except ValueError as exc:
            entry["swap_valuation_error"] = str(exc)
    tick_utc = quote["time_msc"] / 1000 - sample["offset_candidate_hours"] * 3600
    if _reference_epoch(ntp, time.monotonic) - tick_utc > 3:
        report["status"] = "snapshot_expired_during_valuation"
    return report


def collect_economics(api, cfg, output, *, ntp_query):
    summary = {"task": 63, "status": "blocked", "symbols": dict.fromkeys(shadow.SYMBOLS, "not_attempted"),
               "orders_sent": False, "telegram_sent": False, "authorizes_order": False}
    try:
        if not probe.safety_ok(cfg):
            raise ValueError("unsafe_configuration")
        probe.guarded_account(api, cfg)
        ntp = fresh_reference(ntp_query, time.monotonic)
        account, observed_at = shadow.timed_account(api, cfg, ntp)
        summary.update(account=probe._account_snapshot(account), account_observed_utc=probe._iso(observed_at))
        for symbol in shadow.SYMBOLS:
            probe.guarded_account(api, cfg)
            probe._connection_stage(output, "task63_symbol_started", symbol=symbol)
            try:
                result = inspect_symbol(api, symbol, fresh_reference(ntp_query, time.monotonic))
            except (OSError, ValueError, KeyError) as exc:
                result = {"symbol": symbol, "status": "valuation_unavailable", "reason": str(exc)}
            probe.guarded_account(api, cfg)
            payload = json.dumps(result, indent=2, allow_nan=False, ensure_ascii=False).encode("utf-8")
            if len(payload) > probe.MAX_FILE_BYTES:
                raise ValueError("report_file_cap_exceeded")
            with (output / f"{symbol}.json").open("xb") as stream:
                stream.write(payload)
            summary["symbols"][symbol] = result["status"]
            probe._connection_stage(output, "task63_symbol_finished", symbol=symbol, status=result["status"])
        summary["status"] = "finished"
    except (OSError, KeyError, ValueError, probe.IdentityBlocked) as exc:
        summary["reason"] = str(exc)
    with (output / "summary.json").open("x", encoding="utf-8") as stream:
        json.dump(summary, stream, indent=2, allow_nan=False)
    return 0 if summary["status"] == "finished" else 2


def collect_gbpusd_preflight(api, cfg, output, *, ntp_query):
    """Refresh the GBPUSD fields that can be established without a live order."""
    summary = {
        "task": 66, "symbol": "GBPUSD", "status": "blocked", "authorizes_order": False,
        "orders_sent": False, "telegram_sent": False,
        "external_evidence_required": ["additional_execution_fees", "adverse_execution",
                                       "deal_clock", "effective_session_and_rollover_calendar",
                                       "directional_adverse_swap_bound"],
    }
    try:
        if not probe.safety_ok(cfg) or getattr(cfg, "ENABLE_DEMO_TIME_LIMIT", None) is not False:
            raise ValueError("unsafe_configuration")
        probe.guarded_account(api, cfg)
        ntp = fresh_reference(ntp_query, time.monotonic)
        account, observed_at = shadow.timed_account(api, cfg, ntp)
        positions, orders = api.positions_get(), api.orders_get()
        if positions is None or orders is None:
            raise ValueError("positions_or_pending_orders_unavailable")
        summary.update(account=probe._account_snapshot(account), account_observed_utc=probe._iso(observed_at),
                       positions=len(positions), pending_orders=len(orders),
                       margin_mode=probe._scalar(getattr(account, "margin_mode", None)))
        if positions or orders:
            raise ValueError("account_has_existing_exposure_or_pending_orders")
        result = inspect_symbol(api, "GBPUSD", ntp, compare_100_ticks=False)
        probe.guarded_account(api, cfg)
        payload = json.dumps(result, indent=2, allow_nan=False).encode("utf-8")
        if len(payload) > probe.MAX_FILE_BYTES:
            raise ValueError("report_file_cap_exceeded")
        with (output / "GBPUSD.json").open("xb") as stream:
            stream.write(payload)
        summary["quote_status"] = result["status"]
        calculations = result.get("calculations", {})
        if (result["status"] != "snapshot_only_no_policy_or_fee_confirmation"
                or len(calculations) != 2
                or any(item["margin_usd"] is None or "signed_swap_per_lot_usd" not in item
                       for item in calculations.values())):
            raise ValueError("gbpusd_live_economics_incomplete")
        summary["status"] = "snapshot_complete_no_go"
    except (OSError, KeyError, ValueError, probe.IdentityBlocked) as exc:
        summary["reason"] = str(exc)
    with (output / "summary.json").open("x", encoding="utf-8") as stream:
        json.dump(summary, stream, indent=2, allow_nan=False)
    return 0 if summary["status"] == "snapshot_complete_no_go" else 2
