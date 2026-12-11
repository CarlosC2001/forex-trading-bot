import logging
import math
import sqlite3
import time
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR

import MetaTrader5 as mt5
from config import ENABLE_MULTI_DEMO


logger = logging.getLogger(__name__)
_last_error_log = {}


def normalize_stop(symbol, price, direction, info=None):
    info = info or mt5.symbol_info(symbol)
    if info is None:
        raise ValueError("información de símbolo no disponible")
    tick_size = float(getattr(info, "trade_tick_size", 0) or 0)
    if tick_size <= 0 or not math.isfinite(tick_size):
        raise ValueError("trade_tick_size inválido")
    rounding = ROUND_FLOOR if direction == "BUY" else ROUND_CEILING
    quotient = Decimal(str(price)) / Decimal(str(tick_size))
    epsilon = Decimal("1e-9")
    if direction == "BUY":
        quotient += epsilon
    else:
        quotient -= epsilon
    units = quotient.to_integral_value(rounding=rounding)
    return round(float(units * Decimal(str(tick_size))), int(info.digits))


def improves_stop(position, new_sl):
    current_sl = float(getattr(position, "sl", 0) or 0)
    if position.type == mt5.POSITION_TYPE_BUY:
        return current_sl == 0 or new_sl > current_sl
    return current_sl == 0 or new_sl < current_sl


def _log_error_once(key, message, interval_seconds=60):
    now = time.monotonic()
    if now - _last_error_log.get(key, 0) >= interval_seconds:
        logger.warning(message)
        _last_error_log[key] = now


def log_manager_error(key, message):
    _log_error_once(key, message)


def move_position_stop(position, desired_sl, tick=None):
    symbol = position.symbol
    ticket = position.ticket
    direction = "BUY" if position.type == mt5.POSITION_TYPE_BUY else "SELL"
    try:
        if ENABLE_MULTI_DEMO:
            from multi_demo import execution_gate, exposure_snapshot, now_utc, pending_stop, reserve_stop, settle_stop
            from mt5_data import calibrate_live_tick_timestamp
            from order_manager import EXPECTED_SERVER, _DEFINITE_REJECTIONS, trading_authorized, verified_multi_position

            if not trading_authorized():
                return False
            execution_gate(entry=False)
            current = mt5.positions_get(ticket=ticket)
            if (not current or exposure_snapshot(current) != exposure_snapshot((position,))
                    or not verified_multi_position(current[0])):
                raise ValueError("la posición cambió o no está atribuida a este gestor")
            outstanding = pending_stop(position.identifier)
            if outstanding is not None:
                if outstanding == (position.sl, position.tp):
                    settle_stop(position.identifier)
                return False
        desired_sl = float(desired_sl)
        if not math.isfinite(desired_sl) or desired_sl <= 0:
            raise ValueError("SL propuesto no válido")
        info = mt5.symbol_info(symbol)
        if info is None:
            raise ValueError("información de símbolo no disponible")
        tick = tick or mt5.symbol_info_tick(symbol)
        if tick is None:
            raise ValueError("cotización no disponible")
        point = float(getattr(info, "point", 0) or 0)
        if point <= 0:
            raise ValueError("point inválido")
        stops = float(getattr(info, "trade_stops_level", 0) or 0)
        freeze = float(getattr(info, "trade_freeze_level", 0) or 0)
        min_distance = max(stops, freeze) * point
        min_distance = max(min_distance, float(getattr(info, "trade_tick_size", 0) or 0))
        new_sl = normalize_stop(symbol, desired_sl, direction, info)
        current_price = float(tick.bid if direction == "BUY" else tick.ask)
        if not math.isfinite(current_price) or current_price <= 0:
            raise ValueError("precio de cierre no válido")
        if direction == "BUY":
            if new_sl >= current_price or current_price - new_sl + 1e-12 < min_distance:
                return False
        elif new_sl <= current_price or new_sl - current_price + 1e-12 < min_distance:
            return False
        if not improves_stop(position, new_sl):
            return False
        current_tp = float(getattr(position, "tp", 0) or 0)
        if ENABLE_MULTI_DEMO:
            clock = calibrate_live_tick_timestamp(tick, now_utc(), symbol, EXPECTED_SERVER)
            if not clock or not -1 <= clock["age_seconds"] <= 60:
                raise ValueError("cotización no verificable para modificar el SL")
            reserve_stop(position.identifier, new_sl, current_tp)
        request = {
            "action": mt5.TRADE_ACTION_SLTP,
            "position": ticket,
            "symbol": symbol,
            "sl": new_sl,
            "tp": current_tp,
        }
        result = mt5.order_send(request)
        if ENABLE_MULTI_DEMO and result is not None:
            if result.retcode in _DEFINITE_REJECTIONS:
                settle_stop(position.identifier)
            elif result.retcode == mt5.TRADE_RETCODE_DONE:
                confirmed = mt5.positions_get(ticket=ticket)
                if (confirmed and confirmed[0].identifier == position.identifier
                        and (confirmed[0].sl, confirmed[0].tp) == (new_sl, current_tp)):
                    settle_stop(position.identifier)
                else:
                    return False
        if result is None:
            _log_error_once((ticket, "none"), f"{symbol} ticket={ticket}: error al modificar SL: {mt5.last_error()}")
            return False
        if result.retcode == mt5.TRADE_RETCODE_DONE:
            logger.info("%s ticket=%s: SL actualizado a %s", symbol, ticket, new_sl)
            return True
        if result.retcode == getattr(mt5, "TRADE_RETCODE_NO_CHANGES", object()):
            return False
        code = result.retcode
        _log_error_once(
            (ticket, code),
            f"{symbol} ticket={ticket}: MT5 rechazó la modificación de SL (retcode={code})",
        )
        return False
    except (TypeError, ValueError, OverflowError, OSError, RuntimeError, sqlite3.Error) as exc:
        _log_error_once((ticket, str(exc)), f"{symbol} ticket={ticket}: SL no modificado: {exc}")
        return False
