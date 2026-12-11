"""Preparación aislada PRACTICE. No contiene ninguna ruta de envío de órdenes."""
import math
from decimal import Decimal, InvalidOperation

from demo_sessions import load_dated_calendar, session_kind

SYMBOLS = ("EURUSD", "GBPUSD", "USDJPY", "XAUUSD", "BTCUSD")
SERVER = "ICMarketsSC-Demo"
VOLUME = Decimal("0.01")


def assess(api, *, expected_login, namespace_ok, symbol, direction, tick, info,
           calendar, now, max_spread, positions, orders):
    """Evaluate technical prerequisites only; never authorize a real submission."""
    account, terminal = api.account_info(), api.terminal_info()
    if (account is None or terminal is None or not terminal.connected
            or account.trade_mode != api.ACCOUNT_TRADE_MODE_DEMO
            or account.login != expected_login or account.server != SERVER
            or account.currency != "USD" or not namespace_ok):
        raise PermissionError("unauthorized_demo_account")
    if not account.trade_allowed or not account.trade_expert or not terminal.trade_allowed or terminal.tradeapi_disabled:
        raise PermissionError("trading_permissions_unavailable")
    if symbol not in SYMBOLS or direction not in ("BUY", "SELL"):
        raise ValueError("symbol_or_direction_invalid")
    if positions is None or orders is None:
        raise ValueError("exposure_unknown")
    if len(positions) >= 3 or any(p.symbol == symbol for p in positions) or orders:
        raise ValueError("exposure_or_pending_order")
    if info is None or info.name != symbol or not info.visible or not info.select:
        raise ValueError("symbol_unavailable")
    try:
        minimum, maximum, step = map(lambda x: Decimal(str(x)), (info.volume_min, info.volume_max, info.volume_step))
        if not all(x.is_finite() for x in (minimum, maximum, step)) or step <= 0 or not minimum <= VOLUME <= maximum or (VOLUME - minimum) % step:
            raise ValueError("fixed_volume_invalid")
    except (InvalidOperation, ArithmeticError, TypeError):
        raise ValueError("fixed_volume_invalid")
    if tick is None or not all(math.isfinite(x) and x > 0 for x in (tick.bid, tick.ask, max_spread)) or not 0 <= tick.ask - tick.bid <= max_spread:
        raise ValueError("quote_or_spread_invalid")
    cal = load_dated_calendar(calendar, now, server=SERVER, symbol=symbol)
    if session_kind(cal, now) != "open":
        raise ValueError("market_closed")
    action = api.ORDER_TYPE_BUY if direction == "BUY" else api.ORDER_TYPE_SELL
    margin = api.order_calc_margin(action, symbol, float(VOLUME), tick.ask if direction == "BUY" else tick.bid)
    if margin is None or not math.isfinite(margin) or margin <= 0 or margin > account.margin_free:
        raise ValueError("margin_unavailable_or_insufficient")
    return {"status": "technical_partial_only", "volume": float(VOLUME), "margin": margin,
            "may_send_order": False, "missing": ["fresh_quote_calibration", "strategy_signal_and_sl_tp", "history_attribution", "execution_integration"]}
