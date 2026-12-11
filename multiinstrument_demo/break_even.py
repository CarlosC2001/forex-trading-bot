import logging
import math

import MetaTrader5 as mt5

from config import STRATEGY_CONFIG
from position_manager import improves_stop, log_manager_error, move_position_stop


logger = logging.getLogger(__name__)


def check_break_even(open_trades, positions=None, ticks=None):
    if positions is None:
        positions = mt5.positions_get()
    if positions is None:
        logger.warning("MT5 no devolvió posiciones para supervisar Break Even")
        return set()

    trades_by_ticket = {trade.get("position_ticket"): trade for trade in open_trades}
    modified = set()
    for position in positions:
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
            trigger_r = float(settings.get("BE_TRIGGER_R", 1.0))
            lock_r = float(settings.get("BE_LOCK_R", 0.10))
            if not math.isfinite(profit_r) or profit_r < trigger_r or lock_r < 0:
                continue
            desired_sl = entry + initial_risk * lock_r if is_buy else entry - initial_risk * lock_r
            if improves_stop(position, desired_sl) and move_position_stop(position, desired_sl, tick):
                modified.add(position.ticket)
                logger.info("Break Even activado: %s ticket=%s (%.2fR)", position.symbol, position.ticket, profit_r)
        except (TypeError, ValueError, OverflowError):
            log_manager_error((position.ticket, "break-even-calculation"), f"Error calculando Break Even para ticket={position.ticket}")
    return modified
