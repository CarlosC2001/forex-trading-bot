"""One-shot, read-only MT5 account check and guarded DEMO identity binding.

The binding step only rewrites the expected account identity and account-state
namespace after the local PowerShell wrapper confirms the user selected the
new DEMO terminal. It never starts MT5, changes the selected account, or sends
or modifies orders.
"""

from __future__ import annotations

import json
import math
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import MetaTrader5 as mt5

import config
from indicators import add_indicators
from mt5_data import calibrate_live_tick_timestamp, get_mt5_dataframe


SYMBOL = "EURUSD"
SERVER = "ICMarketsSC-Demo"
ENTRY_SLIPPAGE_POINTS = 5.0
STOP_SLIPPAGE_POINTS = 5.0


def _finite(value):
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError, OverflowError):
        return False


def _error_code():
    try:
        value = mt5.last_error()
        return value[0] if isinstance(value, tuple) and value else None
    except Exception:
        return None


def _replace_assignment(source, name, value):
    pattern = re.compile(rf"^{re.escape(name)}\s*=.*$", re.MULTILINE)
    replacement = f"{name} = {value!r}"
    result, count = pattern.subn(replacement, source)
    if count != 1:
        raise ValueError(f"Se esperaba una sola asignación de {name} en config.py")
    return result


def _bind_config(active_login):
    old_login = int(config.EXPECTED_ACCOUNT_LOGIN)
    new_namespace = config.account_state_namespace(SERVER, active_login)
    config_path = Path(config.__file__).resolve()
    source = config_path.read_text(encoding="utf-8")
    source = _replace_assignment(source, "PREVIOUS_DEMO_ACCOUNT_LOGIN", old_login)
    source = _replace_assignment(source, "EXPECTED_ACCOUNT_LOGIN", int(active_login))
    source = _replace_assignment(source, "ACCOUNT_STATE_NAMESPACE", new_namespace)
    fd, temporary_name = tempfile.mkstemp(prefix=".config-t44-", suffix=".tmp", dir=config_path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as stream:
            stream.write(source)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, config_path)
    except Exception:
        try:
            os.unlink(temporary_name)
        except OSError:
            pass
        raise
    return new_namespace


def run(terminal_path):
    report = {
        "read_only_mt5_probe": True,
        "symbol": SYMBOL,
        "server_expected": SERVER,
        "account_type": "Standard (dato reportado por el usuario; MT5 no lo expone)",
        "published_standard_commission_reference_usd_per_lot_per_side": 0.0,
        "additional_fees_verified": False,
        "directional_swap_reserve_configured": False,
        "orders_sent_or_modified": False,
        "identity_bound": False,
        "account_login_printed": False,
    }
    initialized = False
    try:
        initialized = bool(mt5.initialize(path=terminal_path, timeout=8000))
        if not initialized:
            report.update(ok=False, stop="mt5_initialize_failed", mt5_error_code=_error_code())
            return report
        terminal = mt5.terminal_info()
        account = mt5.account_info()
        if terminal is None or account is None:
            report.update(ok=False, stop="terminal_or_account_unavailable", mt5_error_code=_error_code())
            return report

        active_login = int(getattr(account, "login", 0) or 0)
        account_is_demo = getattr(account, "trade_mode", None) == mt5.ACCOUNT_TRADE_MODE_DEMO
        server_matches = getattr(account, "server", None) == SERVER
        currency_matches = str(getattr(account, "currency", "") or "").upper() == "USD"
        is_new_identity = active_login > 0 and active_login != int(config.EXPECTED_ACCOUNT_LOGIN)
        report["identity"] = {
            "terminal_connected": bool(getattr(terminal, "connected", False)),
            "terminal_trade_allowed": bool(getattr(terminal, "trade_allowed", False)),
            "account_trade_allowed": bool(getattr(account, "trade_allowed", False)),
            "account_trade_expert": bool(getattr(account, "trade_expert", False)),
            "server_matches": server_matches,
            "account_is_demo": account_is_demo,
            "currency_is_usd": currency_matches,
            "is_new_identity_vs_current_config": is_new_identity,
            "user_confirmation_present": os.environ.get("FOREX_BOT_T44_CONFIRM_BIND") == "YES",
        }
        report["account"] = {
            "balance": float(account.balance),
            "equity": float(account.equity),
            "margin_used": float(account.margin),
            "margin_free": float(account.margin_free),
            "currency": str(account.currency),
            "leverage": int(getattr(account, "leverage", 0) or 0),
        }

        positions = mt5.positions_get()
        orders = mt5.orders_get()
        if positions is None or orders is None:
            report.update(ok=False, stop="positions_or_orders_query_failed", mt5_error_code=_error_code())
            return report
        report["exposure"] = {"positions": len(positions), "pending_orders": len(orders)}
        flat = len(positions) == 0 and len(orders) == 0

        info = mt5.symbol_info(SYMBOL)
        if info is None:
            report["symbol_error"] = {"reason": "symbol_info_unavailable", "mt5_error_code": _error_code()}
            info = None
        if info is not None:
            fields = (
                "select", "visible", "digits", "point", "trade_tick_size",
                "trade_tick_value", "trade_tick_value_loss", "trade_contract_size",
                "currency_base", "currency_profit", "currency_margin", "volume_min",
                "volume_max", "volume_step", "trade_calc_mode", "trade_mode",
                "trade_stops_level", "trade_freeze_level", "swap_mode", "swap_long",
                "swap_short", "swap_rollover3days",
            )
            report["eurusd"] = {field: getattr(info, field, None) for field in fields}

        tick = mt5.symbol_info_tick(SYMBOL) if info is not None else None
        calibration = None
        if tick is not None:
            calibration = calibrate_live_tick_timestamp(
                tick, datetime.now(timezone.utc), SYMBOL, getattr(account, "server", "")
            )
        if calibration is None:
            report["quote"] = {"valid": False, "mt5_error_code": _error_code()}
        else:
            bid, ask = float(tick.bid), float(tick.ask)
            report["quote"] = {
                "valid": True,
                "bid": bid,
                "ask": ask,
                "spread_price": ask - bid,
                "spread_points": (ask - bid) / float(info.point),
                "raw_time_msc": int(calibration["raw_time_msc"]),
                "effective_utc": datetime.fromtimestamp(
                    float(calibration["effective_utc_epoch"]), timezone.utc
                ).isoformat(),
                "age_seconds": float(calibration["age_seconds"]),
                "offset_hours": int(calibration["offset_hours"]),
            }

            volume = float(getattr(info, "volume_min", 0) or 0)
            report["minimum_lot"] = volume
            report["risk_budget_025_pct"] = float(account.equity) * 0.0025
            report["margin_for_minimum_lot"] = {}
            for name, action, price in (
                ("BUY", mt5.ORDER_TYPE_BUY, ask),
                ("SELL", mt5.ORDER_TYPE_SELL, bid),
            ):
                margin = mt5.order_calc_margin(action, SYMBOL, volume, price)
                report["margin_for_minimum_lot"][name] = (
                    float(margin) if margin is not None and _finite(margin) else None
                )

            # Read current closed M15 bars and use the unchanged strategy ATR SL
            # multiplier to form illustrative stops. This does not generate or
            # submit a trading signal.
            risk_rows = []
            try:
                rates = get_mt5_dataframe(SYMBOL, "15m", candles=250)
                if rates is not None and len(rates) >= 60:
                    with_indicators = add_indicators(rates)
                    multiplier = float(config.STRATEGY_CONFIG[SYMBOL]["ATR_SL_MULTIPLIER"])
                    point = float(info.point)
                    tick_size = float(info.trade_tick_size)
                    risk_budget = float(account.equity) * 0.0025
                    for _, row in with_indicators.iloc[-4:-1].iterrows():
                        atr = float(row["atr"])
                        close = float(row["Close"])
                        distance = atr * multiplier
                        sample = {
                            "closed_bar_utc": row.name.isoformat(),
                            "atr": atr,
                            "strategy_sl_distance": distance,
                            "atr_sl_multiplier": multiplier,
                            "gross_risk_at_minimum_lot": {},
                        }
                        for side, action, entry in (
                            ("BUY", mt5.ORDER_TYPE_BUY, ask),
                            ("SELL", mt5.ORDER_TYPE_SELL, bid),
                        ):
                            sign = 1.0 if side == "BUY" else -1.0
                            adverse_entry = entry + sign * ENTRY_SLIPPAGE_POINTS * point
                            sl = close - distance if side == "BUY" else close + distance
                            adverse_sl = sl - sign * STOP_SLIPPAGE_POINTS * point
                            # Round conservatively to the instrument tick grid.
                            adverse_entry = math.ceil(adverse_entry / tick_size) * tick_size if side == "BUY" else math.floor(adverse_entry / tick_size) * tick_size
                            adverse_sl = math.floor(adverse_sl / tick_size) * tick_size if side == "BUY" else math.ceil(adverse_sl / tick_size) * tick_size
                            pnl = None
                            if (side == "BUY" and adverse_sl < adverse_entry) or (side == "SELL" and adverse_sl > adverse_entry):
                                pnl = mt5.order_calc_profit(action, SYMBOL, volume, adverse_entry, adverse_sl)
                            sample["gross_risk_at_minimum_lot"][side] = (
                                {
                                    "cash_loss": abs(float(pnl)),
                                    "within_025_pct_before_unverified_fees_and_swap": abs(float(pnl)) <= risk_budget,
                                }
                                if pnl is not None and _finite(pnl) and float(pnl) < 0
                                else None
                            )
                        risk_rows.append(sample)
            except Exception:
                risk_rows = []
            report["illustrative_atr_sl_risk"] = risk_rows
            report["all_in_entry_status"] = "REJECT: additional fees and directional swap reserve are not configured/verified"

        quote_valid = bool(report.get("quote", {}).get("valid"))
        capital_valid = all(
            _finite(getattr(account, field, None)) and float(getattr(account, field)) >= 0
            for field in ("balance", "equity", "margin", "margin_free")
        )
        identity_valid = (
            bool(getattr(terminal, "connected", False))
            and account_is_demo and server_matches and currency_matches and is_new_identity
            and capital_valid
        )
        user_confirmed = os.environ.get("FOREX_BOT_T44_CONFIRM_BIND") == "YES"
        if identity_valid and flat and user_confirmed and quote_valid:
            namespace = _bind_config(active_login)
            report["identity_bound"] = True
            report["account_state_namespace_set"] = True
            report["state_migration"] = "none; prior files and latches remain untouched"
            report["state_namespace_suffix"] = namespace
        else:
            report["identity_binding_blocked"] = True
            report["identity_binding_requirements"] = {
                "connected_demo_server_usd_new_identity": identity_valid,
                "account_financial_values_valid": capital_valid,
                "zero_positions_and_pending_orders": flat,
                "calibrated_current_quote": quote_valid,
                "explicit_local_user_confirmation": user_confirmed,
            }
        report["ok"] = identity_valid and flat and quote_valid
        return report
    except Exception as exc:
        # Do not include exception context that could accidentally expose an
        # account identifier; record only the exception class and MT5 error code.
        report.update(ok=False, stop=type(exc).__name__, mt5_error_code=_error_code())
        return report
    finally:
        if initialized:
            mt5.shutdown()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(json.dumps({"ok": False, "stop": "expected_existing_terminal_path"}))
        raise SystemExit(2)
    result = run(sys.argv[1])
    output = json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True)
    print(output)
    if result.get("identity_bound"):
        raise SystemExit(0)
    raise SystemExit(1)
