"""One read-only MT5 valuation pass after Tarea 38 clock validation."""

from __future__ import annotations

import json
import math
import sys
import time
from datetime import datetime, timezone
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import MetaTrader5 as mt5
import config
from conservative_risk import size_order_conservatively


SYMBOL = "EURUSD"
SLIPPAGE_POINTS = (0, 1, 2, 5)
VERIFIED_CURRENT_SERVER_OFFSET_HOURS = 2
STOP_DISTANCE_POINTS = 5
LARGE_STOP_DISTANCE_POINTS = 1000
OUTPUT_DIR = Path(sys.argv[1]).resolve()
REFERENCE_BEFORE = datetime.fromisoformat(sys.argv[2]).astimezone(timezone.utc)
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
REPORT_PATH = OUTPUT_DIR / "monetary_probe.json"
EVENT_PATH = OUTPUT_DIR / "stages.jsonl"
STARTED = time.monotonic()
initialized = False
report = {
    "task": "TAREA 38",
    "status": "running",
    "symbol": SYMBOL,
    "independent_utc_reference_before": REFERENCE_BEFORE.isoformat(),
    "configuration": {
        "TRADING_MODE": config.TRADING_MODE,
        "ALLOW_REAL_TRADING": config.ALLOW_REAL_TRADING,
        "ENABLE_CONSERVATIVE_RISK": config.ENABLE_CONSERVATIVE_RISK,
    },
    "order_api_called": False,
    "position_or_order_mutations": False,
    "persistent_trading_state_touched": False,
    "volume_model": {
        "account_equity_source": "current DEMO account_info().equity",
        "risk_percent": 0.25,
        "aggregate_remaining_assumption": "full 1% remaining for isolated sizing diagnostic; no portfolio positions queried",
        "stop_distance_points": STOP_DISTANCE_POINTS,
        "slippage_scenarios_points_each_entry_and_stop": list(SLIPPAGE_POINTS),
        "hypothetical_only": True,
    },
}


def now_utc():
    return datetime.now(timezone.utc)


def log(stage, state, **fields):
    event = {
        "system_utc": now_utc().isoformat(),
        "elapsed_seconds": round(time.monotonic() - STARTED, 4),
        "stage": stage,
        "state": state,
        **fields,
    }
    with EVENT_PATH.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, sort_keys=True) + "\n")
        handle.flush()


def last_error():
    try:
        return mt5.last_error()
    except Exception as exc:
        return type(exc).__name__


def finite_positive(value):
    try:
        return math.isfinite(float(value)) and float(value) > 0
    except (TypeError, ValueError, OverflowError):
        return False


def round_price(price, tick_size, digits, upward):
    mode = ROUND_CEILING if upward else ROUND_FLOOR
    n = (Decimal(str(price)) / Decimal(str(tick_size))).to_integral_value(rounding=mode)
    return round(float(n * Decimal(str(tick_size))), int(digits))


class StopDiagnostic(RuntimeError):
    pass


try:
    log("process", "started", python=sys.version.split()[0])
    log("mt5_initialize", "started")
    initialized = bool(mt5.initialize())
    if not initialized:
        raise StopDiagnostic(f"mt5.initialize failed: {last_error()}")
    log("mt5_initialize", "finished")

    terminal = mt5.terminal_info()
    account = mt5.account_info()
    if terminal is None or account is None:
        raise StopDiagnostic(f"terminal/account query failed: {last_error()}")
    identity = {
        "terminal_connected": bool(getattr(terminal, "connected", False)),
        "server": getattr(account, "server", None),
        "server_matches_authorized": getattr(account, "server", None) == config.EXPECTED_SERVER,
        "authorized_login_matches": int(getattr(account, "login", 0) or 0) == int(config.EXPECTED_ACCOUNT_LOGIN),
        "account_is_demo": getattr(account, "trade_mode", None) == mt5.ACCOUNT_TRADE_MODE_DEMO,
        "account_currency": getattr(account, "currency", None),
        "equity": getattr(account, "equity", None),
        "margin_free": getattr(account, "margin_free", None),
    }
    report["identity"] = identity
    log("validate_identity", "finished", **{k: v for k, v in identity.items() if k != "equity"})
    if not all((identity["terminal_connected"], identity["server_matches_authorized"],
                identity["authorized_login_matches"], identity["account_is_demo"])):
        raise StopDiagnostic("DEMО identity gate failed")

    log("read_quote_and_symbol", "started")
    system_before = now_utc()
    info = mt5.symbol_info(SYMBOL)
    tick = mt5.symbol_info_tick(SYMBOL)
    system_after = now_utc()
    if info is None or tick is None:
        raise StopDiagnostic(f"EURUSD symbol/tick query failed: {last_error()}")
    bid, ask = float(tick.bid), float(tick.ask)
    tick_time = int(getattr(tick, "time", 0) or 0)
    tick_time_msc = int(getattr(tick, "time_msc", 0) or 0)
    tick_epoch = tick_time_msc / 1000.0
    raw_delta = tick_epoch - system_after.timestamp()
    estimated_offset = int(round(raw_delta / 3600.0))
    quote_age = estimated_offset * 3600.0 - raw_delta
    # This correction is scoped to this live EURUSD tick on the verified
    # ICMarketsSC-Demo server; it is not applied to other instruments/history.
    report["raw_quote_observation"] = {
        "system_utc_before_call": system_before.isoformat(),
        "system_utc_after_call": system_after.isoformat(),
        "tick_time_original": tick_time,
        "tick_time_msc_original": tick_time_msc,
        "raw_delta_tick_minus_system_seconds": raw_delta,
        "candidate_offset_hours": estimated_offset,
        "effective_age_after_candidate_offset_seconds": quote_age,
        "symbol_info_time_original": getattr(info, "time", None),
        "bid": bid,
        "ask": ask,
        "flags": getattr(tick, "flags", None),
    }
    if getattr(account, "server", None) != config.EXPECTED_SERVER or estimated_offset != VERIFIED_CURRENT_SERVER_OFFSET_HOURS:
        raise StopDiagnostic("server/offset no longer matches the independently validated live EURUSD offset")
    if not (finite_positive(bid) and finite_positive(ask) and ask >= bid):
        raise StopDiagnostic("Bid/Ask invalid")
    if quote_age < -5 or quote_age > 60:
        raise StopDiagnostic(f"quote freshness gate failed after verified +{estimated_offset}h offset: age={quote_age:.3f}s")
    if not bool(getattr(info, "visible", True)):
        raise StopDiagnostic("EURUSD not visible; no symbol selection will be changed")
    if tick_time > 0 and abs(tick_time - tick_time_msc // 1000) > 1:
        raise StopDiagnostic("tick.time and tick.time_msc disagree")
    info_time = int(getattr(info, "time", 0) or 0)
    if info_time > 0 and tick_time > 0 and abs(info_time - tick_time) > 1:
        raise StopDiagnostic("symbol_info.time and tick.time disagree")

    report["quote"] = {
        "system_utc_before_call": system_before.isoformat(),
        "system_utc_after_call": system_after.isoformat(),
        "independent_reference_before_utc": REFERENCE_BEFORE.isoformat(),
        "tick_time_original": tick_time,
        "tick_time_msc_original": tick_time_msc,
        "verified_live_offset_hours_applied_to_timestamp_only": estimated_offset,
        "tick_time_effective_utc": datetime.fromtimestamp(tick_epoch - estimated_offset * 3600, timezone.utc).isoformat(),
        "symbol_info_time_original": getattr(info, "time", None),
        "symbol_info_time_msc_original": getattr(info, "time_msc", None),
        "effective_age_seconds_after_verified_offset": quote_age,
        "bid": bid,
        "ask": ask,
        "spread_price": ask - bid,
        "spread_points": (ask - bid) / float(info.point),
        "flags": getattr(tick, "flags", None),
        "bid_ask_valid": True,
    }
    log("read_quote_and_symbol", "finished", time_msc_original=tick_time_msc,
        age_vs_system_utc_seconds=quote_age, bid=bid, ask=ask)

    required = ("point", "trade_tick_size", "digits", "volume_min", "volume_max", "volume_step", "trade_contract_size")
    if any(not hasattr(info, name) for name in required):
        raise StopDiagnostic("required symbol sizing specification unavailable")
    point = float(info.point)
    tick_size = float(info.trade_tick_size)
    digits = int(info.digits)
    minimum_volume = float(info.volume_min)
    report["symbol_specs"] = {
        name: getattr(info, name, None)
        for name in (
            "point", "trade_tick_size", "trade_tick_value", "trade_tick_value_profit", "trade_tick_value_loss",
            "trade_contract_size", "currency_base", "currency_profit", "currency_margin", "volume_min",
            "volume_max", "volume_step", "volume_limit", "trade_calc_mode", "trade_mode", "trade_exemode",
            "trade_stops_level", "trade_freeze_level",
        )
    }

    # Historical deal fields were observed as zero; this is a clearly labeled
    # historical-observation scenario only, never a production config/default.
    observed_historical_costs = {
        "currency": str(account.currency),
        "commission_entry_per_lot": 0.0,
        "commission_exit_per_lot": 0.0,
        "fee_entry_per_lot": 0.0,
        "fee_exit_per_lot": 0.0,
    }
    report["cost_model"] = {
        "sizing_comparison_model": observed_historical_costs,
        "source": "historical EURUSD deals returned zero fields; diagnostic comparison only, not a verified current tariff and not used to authorize an entry",
        "swap_in_sizing": False,
        "production_cost_map_unchanged": True,
    }

    current_equity = float(account.equity)
    current_free_margin = float(account.margin_free)
    if not finite_positive(current_equity) or not math.isfinite(current_free_margin) or current_free_margin < 0:
        raise StopDiagnostic("account equity/free margin unavailable")
    aggregate_remaining = current_equity * 1.0 / 100.0

    rows = []
    log("mt5_valuation_calls", "started")
    for direction in ("BUY", "SELL"):
        action = mt5.ORDER_TYPE_BUY if direction == "BUY" else mt5.ORDER_TYPE_SELL
        base_quote = ask if direction == "BUY" else bid
        stop_distance = Decimal(STOP_DISTANCE_POINTS) * Decimal(str(point))
        # BUY SL is below executable Bid; SELL SL is above executable Ask.
        requested_sl = (Decimal(str(bid)) - stop_distance) if direction == "BUY" else (Decimal(str(ask)) + stop_distance)
        requested_sl = round_price(requested_sl, tick_size, digits, upward=(direction == "SELL"))
        for slippage in SLIPPAGE_POINTS:
            signed_slippage = Decimal(1 if direction == "BUY" else -1) * Decimal(slippage) * Decimal(str(point))
            adverse_entry = round_price(
                Decimal(str(base_quote)) + signed_slippage,
                tick_size, digits, upward=(direction == "BUY"),
            )
            adverse_stop = round_price(
                Decimal(str(requested_sl)) - signed_slippage,
                tick_size, digits, upward=(direction == "SELL"),
            )
            gross_min = mt5.order_calc_profit(action, SYMBOL, minimum_volume, adverse_entry, adverse_stop)
            gross_1lot = mt5.order_calc_profit(action, SYMBOL, 1.0, adverse_entry, adverse_stop)
            margin_min_quote = mt5.order_calc_margin(action, SYMBOL, minimum_volume, base_quote)
            margin_min_adverse = mt5.order_calc_margin(action, SYMBOL, minimum_volume, adverse_entry)
            if any(v is None or not math.isfinite(float(v)) for v in (gross_min, gross_1lot, margin_min_quote, margin_min_adverse)):
                raise StopDiagnostic(f"MT5 valuation returned None/invalid for {direction}, slip={slippage}: {last_error()}")
            sizing = size_order_conservatively(
                mt5,
                symbol=SYMBOL,
                direction=direction,
                bid=bid,
                ask=ask,
                stop_loss=requested_sl,
                equity=current_equity,
                aggregate_risk_remaining_money=aggregate_remaining,
                margin_free_money=current_free_margin,
                risk_percent=0.25,
                entry_slippage_points=slippage,
                stop_slippage_points=slippage,
                costs=observed_historical_costs,
                symbol_volume_remaining=(float(info.volume_limit) if float(getattr(info, "volume_limit", 0) or 0) > 0 else None),
            )
            if (adverse_entry != sizing.adverse_entry_price
                    or adverse_stop != sizing.adverse_stop_price):
                raise StopDiagnostic("diagnostic adverse prices do not match conservative contract rounding")
            row = {
                "direction": direction,
                "slippage_points_each_entry_and_stop": slippage,
                "base_executable_quote": base_quote,
                "requested_sl": requested_sl,
                "adverse_entry": adverse_entry,
                "adverse_stop": adverse_stop,
                "mt5_order_calc_profit_minimum_volume_account_currency": gross_min,
                "mt5_order_calc_profit_1_lot_account_currency": gross_1lot,
                "mt5_order_calc_margin_minimum_volume_at_quote_account_currency": margin_min_quote,
                "mt5_order_calc_margin_minimum_volume_at_adverse_entry_account_currency": margin_min_adverse,
                "minimum_volume_fits_margin_free": max(float(margin_min_quote), float(margin_min_adverse)) <= current_free_margin,
                "conservative_contract": sizing.record(),
            }
            if sizing.accepted:
                direct = mt5.order_calc_profit(action, SYMBOL, sizing.volume, sizing.adverse_entry_price, sizing.adverse_stop_price)
                margin_quote = mt5.order_calc_margin(action, SYMBOL, sizing.volume, sizing.quote_price)
                margin_adverse = mt5.order_calc_margin(action, SYMBOL, sizing.volume, sizing.adverse_entry_price)
                if any(v is None or not math.isfinite(float(v)) for v in (direct, margin_quote, margin_adverse)):
                    raise StopDiagnostic(f"MT5 candidate valuation returned None/invalid: {last_error()}")
                row["contract_comparison"] = {
                    "direct_mt5_gross_loss_at_candidate_volume": abs(float(direct)),
                    "contract_adverse_risk_including_explicit_diagnostic_costs": sizing.adverse_risk_money,
                    "risk_values_match_within_0_01": abs(abs(float(direct)) - float(sizing.adverse_risk_money)) <= 0.01,
                    "mt5_candidate_margin_at_quote": margin_quote,
                    "mt5_candidate_margin_at_adverse_entry": margin_adverse,
                    "contract_margin_required": sizing.margin_required_money,
                    "margin_values_match_within_0_01": abs(max(float(margin_quote), float(margin_adverse)) - float(sizing.margin_required_money)) <= 0.01,
                    "candidate_margin_fits_current_free_margin": max(float(margin_quote), float(margin_adverse)) <= current_free_margin,
                }
            rows.append(row)

    # A wider 1000-point hypothetical stop tests the broker minimum-lot floor.
    wide_rows = []
    wide_distance = Decimal(LARGE_STOP_DISTANCE_POINTS) * Decimal(str(point))
    for direction in ("BUY", "SELL"):
        wide_sl = (Decimal(str(bid)) - wide_distance) if direction == "BUY" else (Decimal(str(ask)) + wide_distance)
        wide_sl = round_price(wide_sl, tick_size, digits, upward=(direction == "SELL"))
        action = mt5.ORDER_TYPE_BUY if direction == "BUY" else mt5.ORDER_TYPE_SELL
        for slippage in SLIPPAGE_POINTS:
            decision = size_order_conservatively(
                mt5,
                symbol=SYMBOL,
                direction=direction,
                bid=bid,
                ask=ask,
                stop_loss=wide_sl,
                equity=current_equity,
                aggregate_risk_remaining_money=aggregate_remaining,
                margin_free_money=current_free_margin,
                risk_percent=0.25,
                entry_slippage_points=slippage,
                stop_slippage_points=slippage,
                costs=observed_historical_costs,
                symbol_volume_remaining=None,
            )
            wide_rows.append({"direction": direction, "slippage_points": slippage,
                              "sl_distance_points": LARGE_STOP_DISTANCE_POINTS,
                              "decision": decision.record()})

    # Missing production costs must fail closed. This does not alter config.
    missing_costs_check = size_order_conservatively(
        mt5,
        symbol=SYMBOL,
        direction="BUY",
        bid=bid,
        ask=ask,
        stop_loss=round_price(bid - STOP_DISTANCE_POINTS * point, tick_size, digits, upward=False),
        equity=current_equity,
        aggregate_risk_remaining_money=aggregate_remaining,
        margin_free_money=current_free_margin,
        risk_percent=0.25,
        entry_slippage_points=5,
        stop_slippage_points=5,
        costs=None,
        symbol_volume_remaining=None,
    )
    report["valuations"] = rows
    report["minimum_volume_rejection_scenarios"] = wide_rows
    report["missing_explicit_costs_contract_check"] = missing_costs_check.record()
    report["status"] = "completed"
    log("mt5_valuation_calls", "finished", scenario_count=len(rows), minimum_volume_scenarios=len(wide_rows))
except StopDiagnostic as exc:
    report["status"] = "blocked"
    report["blocking_reason"] = str(exc)
    log("diagnostic", "blocked", reason=str(exc))
except Exception as exc:
    report["status"] = "failed"
    report["error_type"] = type(exc).__name__
    report["error"] = str(exc)
    log("diagnostic", "failed", error_type=type(exc).__name__)
finally:
    if initialized:
        log("mt5_shutdown", "started")
        try:
            mt5.shutdown()
            log("mt5_shutdown", "finished")
        except Exception as exc:
            log("mt5_shutdown", "failed", error_type=type(exc).__name__)
    report["finished_system_utc"] = now_utc().isoformat()
    report["elapsed_seconds"] = round(time.monotonic() - STARTED, 4)
    report["output_directory"] = str(OUTPUT_DIR)
    REPORT_PATH.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))

if report["status"] != "completed":
    raise SystemExit(2)
