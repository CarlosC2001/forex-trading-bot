import logging
import math
import time
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR

import MetaTrader5 as mt5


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
        request = {
            "action": mt5.TRADE_ACTION_SLTP,
            "position": ticket,
            "symbol": symbol,
            "sl": new_sl,
            "tp": current_tp,
        }
        result = mt5.order_send(request)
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
    except (TypeError, ValueError, OverflowError) as exc:
        _log_error_once((ticket, str(exc)), f"{symbol} ticket={ticket}: SL no modificado: {exc}")
        return False
