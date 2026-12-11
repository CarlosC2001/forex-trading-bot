"""Bounded, read-only MT5 EURUSD risk contract diagnostic for Tarea 37.

This script only initializes/reads MT5, queries history, and calls the MT5
valuation APIs. It never changes account settings, files used by the bot, or
trading state. Run under an external process supervisor with a 90 s / 512 MiB
limit; output artifacts are written only to the supplied diagnostic directory.
"""

from __future__ import annotations

import json
import math
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import MetaTrader5 as mt5  # noqa: E402
import config  # noqa: E402
from conservative_risk import size_order_conservatively  # noqa: E402


SYMBOL = "EURUSD"
SLIPPAGE_SCENARIOS = (0, 1, 2, 5)
HISTORY_START = datetime(2026, 8, 1, tzinfo=timezone.utc)
METADATA_ONLY = len(sys.argv) > 2 and sys.argv[2] == "metadata-only"
started = time.monotonic()
out_dir = Path(sys.argv[1]).resolve()
out_dir.mkdir(parents=True, exist_ok=True)  # supervisor creates this fresh directory before launch
events_path = out_dir / "stages.jsonl"
report_path = out_dir / "report.json"


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def json_safe(value):
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat()
    if isinstance(value, (str, int, float, bool)) or value is None:
        if isinstance(value, float) and not math.isfinite(value):
            return str(value)
        return value
    return str(value)


def event(stage, state, **fields):
    row = {
        "time_utc": utc_now(),
        "elapsed_seconds": round(time.monotonic() - started, 4),
        "stage": stage,
        "state": state,
    }
    row.update(json_safe(fields))
    with events_path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
        stream.flush()


class DiagnosticStop(RuntimeError):
    pass


def last_error():
    try:
        err = mt5.last_error()
        return {"code": err[0], "message": err[1]} if isinstance(err, tuple) else json_safe(err)
    except Exception as exc:  # no credentials or account identifiers are emitted
        return {"unavailable": type(exc).__name__}


def stage(name, operation):
    event(name, "started")
    t0 = time.monotonic()
    try:
        result = operation()
    except DiagnosticStop as exc:
        event(name, "blocked", duration_seconds=round(time.monotonic() - t0, 4), reason=str(exc))
        raise
    except Exception as exc:
        event(name, "failed", duration_seconds=round(time.monotonic() - t0, 4), error_type=type(exc).__name__)
        raise
    event(name, "finished", duration_seconds=round(time.monotonic() - t0, 4))
    return result


def finite_positive(value):
    try:
        return math.isfinite(float(value)) and float(value) > 0
    except (TypeError, ValueError, OverflowError):
        return False


def price_round(price, tick_size, digits, upward):
    from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR

    mode = ROUND_CEILING if upward else ROUND_FLOOR
    units = (Decimal(str(price)) / Decimal(str(tick_size))).to_integral_value(rounding=mode)
    return round(float(units * Decimal(str(tick_size))), int(digits))


report = {
    "task": "TAREA 37",
    "status": "running",
    "symbol": SYMBOL,
    "history_period_utc": {"start_inclusive": HISTORY_START, "end_exclusive": datetime.now(timezone.utc)},
    "order_api_called": False,
    "trading_configuration_changed": False,
    "persistent_trading_state_touched": False,
    "configuration_snapshot": {
        "TRADING_MODE": config.TRADING_MODE,
        "ALLOW_REAL_TRADING": config.ALLOW_REAL_TRADING,
        "ENABLE_CONSERVATIVE_RISK": config.ENABLE_CONSERVATIVE_RISK,
    },
    "diagnostic_mode": "metadata_only_after_invalid_quote" if METADATA_ONLY else "full_read_only",
}
initialized = False

try:
    event("python_process", "started", python=sys.version.split()[0])
    stage("mt5_imported", lambda: True)

    def initialize_mt5():
        global initialized
        initialized = bool(mt5.initialize())
        if not initialized:
            raise DiagnosticStop(f"mt5.initialize falló: {last_error()}")
        return True

    stage("mt5_initialize", initialize_mt5)

    def validate_identity():
        terminal = mt5.terminal_info()
        account = mt5.account_info()
        if terminal is None or account is None:
            raise DiagnosticStop(f"terminal/account_info no disponible: {last_error()}")
        server_match = getattr(account, "server", None) == config.EXPECTED_SERVER
        login_match = int(getattr(account, "login", 0) or 0) == int(config.EXPECTED_ACCOUNT_LOGIN)
        demo = getattr(account, "trade_mode", None) == mt5.ACCOUNT_TRADE_MODE_DEMO
        connected = bool(getattr(terminal, "connected", False))
        result = {
            "connected": connected,
            "server": getattr(account, "server", None),
            "server_matches_authorized": server_match,
            "authorized_login_matches": login_match,
            "account_is_demo": demo,
            "account_currency": getattr(account, "currency", None),
            "margin_free": getattr(account, "margin_free", None),
            "equity": getattr(account, "equity", None),
        }
        if not (connected and server_match and login_match and demo):
            raise DiagnosticStop("identidad de terminal/cuenta no coincide con la DEMO autorizada")
        return result

    identity = stage("validate_demo_identity", validate_identity)
    report["identity"] = identity
    # The account login was compared in memory but is never written to the report.
    # Remove any accidental future addition of the raw identifier here.
    report["identity"].pop("login", None)

    def get_symbol_snapshot():
        info = mt5.symbol_info(SYMBOL)
        if info is None:
            raise DiagnosticStop(f"symbol_info({SYMBOL}) no disponible: {last_error()}")
        tick = None
        bid = ask = quote_time = age = None
        if not METADATA_ONLY:
            tick = mt5.symbol_info_tick(SYMBOL)
            if tick is None:
                raise DiagnosticStop(f"symbol_info_tick({SYMBOL}) no disponible: {last_error()}")
            now = datetime.now(timezone.utc).timestamp()
            quote_time = float(getattr(tick, "time_msc", 0) or 0) / 1000.0
            age = now - quote_time if quote_time > 0 else float("inf")
            bid, ask = float(getattr(tick, "bid", 0) or 0), float(getattr(tick, "ask", 0) or 0)
            if not (finite_positive(bid) and finite_positive(ask) and ask >= bid):
                raise DiagnosticStop("cotización Bid/Ask inválida")
            if age > 60 or age < -5:
                raise DiagnosticStop(f"cotización fuera de vigencia (edad {age:.2f}s)")
        fields = (
            "select", "visible", "digits", "point", "trade_tick_size", "trade_tick_value",
            "trade_tick_value_profit", "trade_tick_value_loss", "trade_contract_size",
            "currency_base", "currency_profit", "currency_margin", "volume_min", "volume_max",
            "volume_step", "volume_limit", "trade_calc_mode", "trade_mode", "trade_exemode",
            "trade_stops_level", "trade_freeze_level", "spread", "swap_mode", "swap_long",
            "swap_short", "swap_rollover3days",
        )
        snapshot = {field: getattr(info, field, None) for field in fields}
        snapshot.update({
            "symbol": SYMBOL,
            "bid": bid,
            "ask": ask,
            "spread_price": ask - bid if bid is not None and ask is not None else None,
            "spread_points": (ask - bid) / float(info.point) if bid is not None and ask is not None and finite_positive(info.point) else None,
            "quote_time_utc": datetime.fromtimestamp(quote_time, tz=timezone.utc) if quote_time else None,
            "quote_age_seconds": age,
            "quote_not_queried": METADATA_ONLY,
        })
        if not bool(getattr(info, "select", True)) and not bool(getattr(info, "visible", False)):
            # Do not select or alter Market Watch from this read-only diagnostic.
            raise DiagnosticStop("EURUSD no está disponible/seleccionado; no se modificará Market Watch")
        return info, tick, snapshot

    info, tick, symbol_snapshot = stage(
        "symbol_specs_only" if METADATA_ONLY else "symbol_and_quote", get_symbol_snapshot
    )
    report["eurusd_specifications"] = symbol_snapshot

    def read_history_costs():
        end = datetime.now(timezone.utc)
        deals = mt5.history_deals_get(HISTORY_START, end)
        if deals is None:
            return {
                "available": False,
                "error": last_error(),
                "eurusd_trade_deal_count": 0,
                "eurusd_bot_magic_deal_count": 0,
                "distinct_position_count": 0,
                "cost_fields_available": {"commission": False, "fee": False, "swap": False},
                "signed_cost_totals_all_eurusd_deals_account_currency": None,
                "signed_cost_totals_bot_magic_account_currency": None,
                "historical_max_cost_per_lot_by_entry_exit_account_currency": {
                    "currency": getattr(mt5.account_info(), "currency", None),
                    "commission_entry_per_lot": None,
                    "commission_exit_per_lot": None,
                    "fee_entry_per_lot": None,
                    "fee_exit_per_lot": None,
                },
                "note": "History query unavailable; cost components remain unknown and conservative sizing must reject.",
                "deals": [],
            }
        all_deals = list(deals)
        buy_type = getattr(mt5, "DEAL_TYPE_BUY", 0)
        sell_type = getattr(mt5, "DEAL_TYPE_SELL", 1)
        trade_deals = [d for d in all_deals if getattr(d, "symbol", "") == SYMBOL and getattr(d, "type", None) in (buy_type, sell_type)]
        eurusd_positions = {int(getattr(d, "position_id", 0) or 0) for d in trade_deals} - {0}
        commission_type_names = (
            "DEAL_TYPE_COMMISSION", "DEAL_TYPE_COMMISSION_DAILY", "DEAL_TYPE_COMMISSION_MONTHLY",
            "DEAL_TYPE_COMMISSION_AGENT_DAILY", "DEAL_TYPE_COMMISSION_AGENT_MONTHLY", "DEAL_TYPE_CHARGE",
        )
        commission_types = {getattr(mt5, name) for name in commission_type_names if hasattr(mt5, name)}
        separate_commission_deals = [
            d for d in all_deals
            if getattr(d, "type", None) in commission_types
            and (getattr(d, "symbol", "") == SYMBOL
                 or int(getattr(d, "position_id", 0) or 0) in eurusd_positions)
        ]
        unallocated_commission_deals = [
            d for d in all_deals
            if getattr(d, "type", None) in commission_types
            and getattr(d, "symbol", "") != SYMBOL
            and int(getattr(d, "position_id", 0) or 0) not in eurusd_positions
        ]
        in_code = getattr(mt5, "DEAL_ENTRY_IN", 0)
        out_code = getattr(mt5, "DEAL_ENTRY_OUT", 1)
        phase_groups = defaultdict(lambda: {"volume": 0.0, "commission": 0.0, "fee": 0.0, "swap": 0.0, "deals": 0})
        for deal in trade_deals:
            position_id = int(getattr(deal, "position_id", 0) or 0)
            entry = getattr(deal, "entry", None)
            phase = "entry" if entry == in_code else "exit" if entry == out_code else "other"
            key = (position_id, phase)
            group = phase_groups[key]
            group["volume"] += float(getattr(deal, "volume", 0) or 0)
            group["commission"] += float(getattr(deal, "commission", 0) or 0)
            group["fee"] += float(getattr(deal, "fee", 0) or 0)
            group["swap"] += float(getattr(deal, "swap", 0) or 0)
            group["deals"] += 1

        def rates(field):
            result = {"entry": [], "exit": []}
            for (_, phase), group in phase_groups.items():
                amount = abs(group[field])
                if phase in result and group["volume"] > 0:
                    result[phase].append(amount / group["volume"])
            return {
                phase: (max(values) if values else None)
                for phase, values in result.items()
            }

        commission_present = any(hasattr(d, "commission") for d in trade_deals)
        fee_present = any(hasattr(d, "fee") for d in trade_deals)
        swap_present = any(hasattr(d, "swap") for d in trade_deals)
        bot_deals = [d for d in trade_deals if getattr(d, "magic", None) == config.BOT_MAGIC]
        grouped_totals = {
            "commission": sum(float(getattr(d, "commission", 0) or 0) for d in trade_deals),
            "fee": sum(float(getattr(d, "fee", 0) or 0) for d in trade_deals),
            "swap": sum(float(getattr(d, "swap", 0) or 0) for d in trade_deals),
        }
        bot_totals = {
            "commission": sum(float(getattr(d, "commission", 0) or 0) for d in bot_deals),
            "fee": sum(float(getattr(d, "fee", 0) or 0) for d in bot_deals),
            "swap": sum(float(getattr(d, "swap", 0) or 0) for d in bot_deals),
        }
        def separate_totals(records):
            return {
                "record_count": len(records),
                "deal_type_counts": dict(Counter(str(getattr(d, "type", None)) for d in records)),
                "profit_field_sum": sum(float(getattr(d, "profit", 0) or 0) for d in records),
                "commission_field_sum": sum(float(getattr(d, "commission", 0) or 0) for d in records),
                "fee_field_sum": sum(float(getattr(d, "fee", 0) or 0) for d in records),
                "swap_field_sum": sum(float(getattr(d, "swap", 0) or 0) for d in records),
                "currency_context": "account currency USD; separate-deal allocation can remain ambiguous",
            }
        times = [int(getattr(d, "time_msc", 0) or 0) for d in trade_deals if int(getattr(d, "time_msc", 0) or 0) > 0]
        observed_costs = {
            "currency": getattr(mt5.account_info(), "currency", None),
            "commission_entry_per_lot": rates("commission")["entry"] if commission_present else None,
            "commission_exit_per_lot": rates("commission")["exit"] if commission_present else None,
            "fee_entry_per_lot": rates("fee")["entry"] if fee_present else None,
            "fee_exit_per_lot": rates("fee")["exit"] if fee_present else None,
        }
        return {
            "available": True,
            "history_start_utc": HISTORY_START,
            "history_end_utc": end,
            "eurusd_trade_deal_count": len(trade_deals),
            "all_account_deal_record_count": len(all_deals),
            "eurusd_bot_magic_deal_count": len(bot_deals),
            "distinct_position_count": len({int(getattr(d, "position_id", 0) or 0) for d in trade_deals}),
            "coverage_first_deal_utc": datetime.fromtimestamp(min(times) / 1000, tz=timezone.utc) if times else None,
            "coverage_last_deal_utc": datetime.fromtimestamp(max(times) / 1000, tz=timezone.utc) if times else None,
            "cost_fields_available": {"commission": commission_present, "fee": fee_present, "swap": swap_present},
            "signed_cost_totals_all_eurusd_deals_account_currency": grouped_totals,
            "signed_cost_totals_bot_magic_account_currency": bot_totals,
            "separately_posted_commission_or_charge_deals_associated_with_eurusd": separate_totals(separate_commission_deals),
            "commission_or_charge_deals_not_allocatable_to_eurusd": separate_totals(unallocated_commission_deals),
            "account_deal_type_counts": dict(Counter(str(getattr(d, "type", None)) for d in all_deals)),
            "historical_max_cost_per_lot_by_entry_exit_account_currency": observed_costs,
            "other_entry_phase_deal_count": sum(g["deals"] for (_, phase), g in phase_groups.items() if phase == "other"),
            "note": "Sampled historical deal fields only; not a current/future tariff guarantee. Unknown components remain unavailable.",
            "deals": trade_deals,
        }

    history = stage("eurusd_deal_cost_history", read_history_costs)
    history_deals = history.pop("deals", [])
    report["historical_costs"] = history

    def run_valuations():
        account = mt5.account_info()
        results = []
        trade_mode = getattr(info, "trade_mode", None)
        permitted_modes = {
            getattr(mt5, "SYMBOL_TRADE_MODE_FULL", object()),
            getattr(mt5, "SYMBOL_TRADE_MODE_LONGONLY", object()),
            getattr(mt5, "SYMBOL_TRADE_MODE_SHORTONLY", object()),
        }
        if trade_mode not in permitted_modes:
            raise DiagnosticStop("modo actual del símbolo no admite nuevas posiciones; no se calculará sizing")
        point = float(info.point)
        tick_size = float(info.trade_tick_size)
        digits = int(info.digits)
        distance = max(
            1000 * point,
            (float(getattr(info, "trade_stops_level", 0) or 0)
             + float(getattr(info, "trade_freeze_level", 0) or 0) + 10) * point,
            20 * tick_size,
        )
        bid, ask = float(tick.bid), float(tick.ask)
        costs = history["historical_max_cost_per_lot_by_entry_exit_account_currency"]
        gross_rows = []
        for direction in ("BUY", "SELL"):
            action = mt5.ORDER_TYPE_BUY if direction == "BUY" else mt5.ORDER_TYPE_SELL
            base_quote = ask if direction == "BUY" else bid
            sl = (bid - distance) if direction == "BUY" else (ask + distance)
            sl = price_round(sl, tick_size, digits, upward=(direction == "SELL"))
            for slip_points in SLIPPAGE_SCENARIOS:
                sign = 1 if direction == "BUY" else -1
                adverse_entry = price_round(
                    base_quote + sign * slip_points * point,
                    tick_size, digits, upward=(direction == "BUY"),
                )
                adverse_sl = price_round(
                    sl - sign * slip_points * point,
                    tick_size, digits, upward=(direction == "SELL"),
                )
                mt5_profit_001 = mt5.order_calc_profit(action, SYMBOL, float(info.volume_min), adverse_entry, adverse_sl)
                mt5_profit_1lot = mt5.order_calc_profit(action, SYMBOL, 1.0, adverse_entry, adverse_sl)
                mt5_margin_min = mt5.order_calc_margin(action, SYMBOL, float(info.volume_min), adverse_entry)
                mt5_margin_1lot = mt5.order_calc_margin(action, SYMBOL, 1.0, adverse_entry)
                if any(value is None or not math.isfinite(float(value)) for value in (mt5_profit_001, mt5_profit_1lot, mt5_margin_min, mt5_margin_1lot)):
                    row = {
                        "direction": direction, "slippage_points_each_side": slip_points,
                        "adverse_entry": adverse_entry, "adverse_sl": adverse_sl,
                        "mt5_order_calc_profit_min_volume": mt5_profit_001,
                        "mt5_order_calc_profit_1_lot": mt5_profit_1lot,
                        "mt5_order_calc_margin_min_volume": mt5_margin_min,
                        "mt5_order_calc_margin_1_lot": mt5_margin_1lot,
                        "mt5_last_error": last_error(),
                        "contract": {"accepted": False, "reason": "mt5_valuation_unavailable"},
                    }
                    results.append(row)
                    continue
                gross_rows.append({
                    "direction": direction,
                    "slippage_points_each_side": slip_points,
                    "quote_price": base_quote,
                    "adverse_entry_price": adverse_entry,
                    "stop_loss_price": sl,
                    "adverse_stop_price": adverse_sl,
                    "volume_min": float(info.volume_min),
                    "mt5_loss_min_volume_account_currency": abs(float(mt5_profit_001)),
                    "mt5_loss_1_lot_account_currency": abs(float(mt5_profit_1lot)),
                    "mt5_margin_min_volume_account_currency": float(mt5_margin_min),
                    "mt5_margin_1_lot_account_currency": float(mt5_margin_1lot),
                })
                decision = size_order_conservatively(
                    mt5,
                    symbol=SYMBOL,
                    direction=direction,
                    bid=bid,
                    ask=ask,
                    stop_loss=sl,
                    equity=float(account.equity),
                    aggregate_risk_remaining_money=float(account.equity) * 1.0 / 100.0,
                    margin_free_money=float(account.margin_free),
                    risk_percent=0.25,
                    entry_slippage_points=slip_points,
                    stop_slippage_points=slip_points,
                    costs=costs,
                    symbol_volume_remaining=(float(info.volume_limit) if float(getattr(info, "volume_limit", 0) or 0) > 0 else None),
                )
                contract_row = decision.record()
                compare = None
                margin_compare = None
                if decision.accepted:
                    direct_profit = mt5.order_calc_profit(
                        action, SYMBOL, decision.volume, decision.adverse_entry_price, decision.adverse_stop_price
                    )
                    direct_margin_quote = mt5.order_calc_margin(action, SYMBOL, decision.volume, decision.quote_price)
                    direct_margin_adverse = mt5.order_calc_margin(action, SYMBOL, decision.volume, decision.adverse_entry_price)
                    compare = {
                        "mt5_direct_loss_account_currency": abs(float(direct_profit)) if direct_profit is not None else None,
                        "contract_risk_including_observed_costs": decision.adverse_risk_money,
                        "contract_matches_mt5_gross_plus_costs": (
                            direct_profit is not None
                            and abs((abs(float(direct_profit)) + decision.volume * float(decision.costs_per_lot))
                                    - float(decision.adverse_risk_money)) < 0.02
                        ),
                    }
                    margin_compare = {
                        "mt5_margin_at_quote": direct_margin_quote,
                        "mt5_margin_at_adverse_entry": direct_margin_adverse,
                        "contract_margin_required": decision.margin_required_money,
                        "contract_matches_max_mt5_margin": (
                            direct_margin_quote is not None and direct_margin_adverse is not None
                            and abs(max(float(direct_margin_quote), float(direct_margin_adverse))
                                    - float(decision.margin_required_money)) < 0.02
                        ),
                    }
                results.append({
                    "direction": direction,
                    "slippage_points_each_side": slip_points,
                    "quote_price": base_quote,
                    "adverse_entry_price": adverse_entry,
                    "stop_loss_price": sl,
                    "adverse_stop_price": adverse_sl,
                    "mt5_order_calc_profit_min_volume": mt5_profit_001,
                    "mt5_order_calc_profit_1_lot": mt5_profit_1lot,
                    "mt5_order_calc_margin_min_volume": mt5_margin_min,
                    "mt5_order_calc_margin_1_lot": mt5_margin_1lot,
                    "contract": contract_row,
                    "contract_vs_mt5": compare,
                    "margin_comparison": margin_compare,
                })
        # Tiny, deliberately hypothetical equity exercises the minimum-lot rejection.
        tiny = size_order_conservatively(
            mt5,
            symbol=SYMBOL,
            direction="BUY",
            bid=bid,
            ask=ask,
            stop_loss=price_round(bid - distance, tick_size, digits, upward=False),
            equity=1.0,
            aggregate_risk_remaining_money=0.01,
            margin_free_money=float(account.margin_free),
            risk_percent=0.25,
            entry_slippage_points=5,
            stop_slippage_points=5,
            costs=costs,
            symbol_volume_remaining=(float(info.volume_limit) if float(getattr(info, "volume_limit", 0) or 0) > 0 else None),
        )
        return {
            "hypothetical_stop_distance_price": distance,
            "hypothetical_risk_budget_percent_per_trade": 0.25,
            "hypothetical_aggregate_remaining_percent": 1.0,
            "observed_cost_model_used_for_contract_only": costs,
            "mt5_gross_valuation_rows": gross_rows,
            "scenario_rows": results,
            "minimum_volume_incompatibility_check": tiny.record(),
            "caution": "No request was created. The stop distance and sizing capital are diagnostic assumptions; no trade authorization is implied.",
        }

    if METADATA_ONLY:
        report["valuations"] = {
            "status": "not_run",
            "reason": "la única cotización obtenida previamente tenía timestamp futuro; no se consultó un nuevo tick ni se valoraron precios",
            "order_calc_profit_calls": 0,
            "order_calc_margin_calls": 0,
        }
    else:
        report["valuations"] = stage("mt5_profit_margin_and_contract_comparison", run_valuations)
    report["status"] = "completed"
except DiagnosticStop as exc:
    report["status"] = "blocked"
    report["blocking_reason"] = str(exc)
except Exception as exc:
    report["status"] = "failed"
    report["error_type"] = type(exc).__name__
    report["error"] = str(exc)
    event("diagnostic", "failed", error_type=type(exc).__name__)
finally:
    if initialized:
        try:
            event("mt5_shutdown", "started")
            mt5.shutdown()
            event("mt5_shutdown", "finished")
        except Exception as exc:
            event("mt5_shutdown", "failed", error_type=type(exc).__name__)
    event("python_process", "finished", status=report["status"])
    report["finished_utc"] = utc_now()
    report["elapsed_seconds"] = round(time.monotonic() - started, 4)
    report["output_directory"] = str(out_dir)
    report_path.write_text(json.dumps(json_safe(report), ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(json_safe(report), ensure_ascii=False, indent=2, sort_keys=True))

if report["status"] != "completed":
    raise SystemExit(2)
