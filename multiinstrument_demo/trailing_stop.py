import logging
import math

import MetaTrader5 as mt5

from config import STRATEGY_CONFIG
from position_manager import improves_stop, log_manager_error, move_position_stop


logger = logging.getLogger(__name__)


def check_trailing_stop(open_trades, positions=None, ticks=None, skip_tickets=None):
    if positions is None:
        positions = mt5.positions_get()
    if positions is None:
        logger.warning("MT5 no devolvió posiciones para supervisar Trailing Stop")
        return set()

    skip_tickets = skip_tickets or set()
    trades_by_ticket = {trade.get("position_ticket"): trade for trade in open_trades}
    modified = set()
    for position in positions:
        if position.ticket in skip_tickets:
            continue
        trade = trades_by_ticket.get(position.ticket)
        if trade is None:
            continue
        settings = STRATEGY_CONFIG.get(position.symbol)
        if settings is None:
            continue
        try:
            initial_risk = float(trade.get("initial_risk", 0) or 0)
            entry = float(position.price_open)
            if not math.isfinite(initial_risk) or initial_risk <= 0:
                continue
            tick = ticks.get(position.symbol) if ticks is not None else mt5.symbol_info_tick(position.symbol)
            if tick is None:
                continue
            is_buy = position.type == mt5.POSITION_TYPE_BUY
            current_price = float(tick.bid if is_buy else tick.ask)
            profit_distance = current_price - entry if is_buy else entry - current_price
            profit_r = profit_distance / initial_risk
            trigger_r = float(settings.get("TRAILING_TRIGGER_R", 1.5))
            distance_r = float(settings.get("TRAILING_DISTANCE_R", 0.8))
            min_step_r = float(settings.get("TRAILING_MIN_STEP_R", 0.2))
            if not math.isfinite(profit_r) or profit_r < trigger_r:
                continue
            if not all(math.isfinite(value) and value > 0 for value in (distance_r, min_step_r)):
                continue
            current_sl = float(getattr(position, "sl", 0) or 0)
            offset = initial_risk * distance_r
            desired_sl = current_price - offset if is_buy else current_price + offset
            if current_sl:
                step = desired_sl - current_sl if is_buy else current_sl - desired_sl
                if step + 1e-12 < initial_risk * min_step_r:
                    continue
            if improves_stop(position, desired_sl) and move_position_stop(position, desired_sl, tick):
                modified.add(position.ticket)
                logger.info("Trailing Stop actualizado: %s ticket=%s (%.2fR)", position.symbol, position.ticket, profit_r)
        except (TypeError, ValueError, OverflowError):
            log_manager_error((position.ticket, "trailing-calculation"), f"Error calculando Trailing Stop para ticket={position.ticket}")
    return modified
