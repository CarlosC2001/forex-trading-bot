"""Account-wide admission, dated financing and ownership for supervised multi-symbol DEMO."""

import math
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import config
from conservative_risk import swap_debit_only, swap_reserve_details, value_swap_in_account_currency
from deal_history_clock import HistoryClock, raw_deal_time
from demo_sessions import calendar_utc, dated_rollovers, load_dated_calendar, plan_position

SERVER = "ICMarketsSC-Demo"
FILL_WINDOW = timedelta(minutes=2)
SESSION_BUFFER = timedelta(minutes=5)
_RUN_GUARD = None


def analysis_symbols():
    return tuple(symbol for symbol in config.PAIRS if config.MULTI_DEMO_SYMBOLS[symbol]["analyze"])


def validate_configuration():
    if (config.TRADING_MODE != "demo" or config.ALLOW_REAL_TRADING
            or not config.ENABLE_MULTI_DEMO or not config.ENABLE_CONSERVATIVE_RISK
            or config.ENABLE_DEMO_TIME_LIMIT or config.EXPECTED_SERVER != SERVER
            or config.TIMEFRAME != "15m" or not callable(config.MULTI_DEMO_ENTRY_GATE)
            or not config.EXPECTED_ACCOUNT_LOGIN
            or config.EXPECTED_ACCOUNT_LOGIN == config.PREVIOUS_DEMO_ACCOUNT_LOGIN
            or config.MULTI_DEMO_AUTHORIZED_NAMESPACE != config.ACCOUNT_STATE_NAMESPACE
            or config.ACCOUNT_STATE_NAMESPACE != config.account_state_namespace(
                SERVER, config.EXPECTED_ACCOUNT_LOGIN)):
        raise PermissionError("sin autorización separada para DEMO multiinstrumento")
    if (config.RISK_PER_TRADE_PCT, config.MAX_TOTAL_RISK_PCT, config.MAX_OPEN_POSITIONS,
            config.DAILY_LOSS_LIMIT_PCT) != (0.25, 1.0, 3, 1.0):
        raise PermissionError("límites DEMO multiinstrumento incorrectos")


def identity(api):
    validate_configuration()
    account, terminal = api.account_info(), api.terminal_info()
    if (account is None or terminal is None
            or getattr(account, "trade_mode", None) != api.ACCOUNT_TRADE_MODE_DEMO
            or getattr(account, "login", None) != int(config.EXPECTED_ACCOUNT_LOGIN)
            or getattr(account, "server", None) != SERVER
            or getattr(account, "currency", None) != "USD"
            or getattr(terminal, "connected", None) is not True):
        raise PermissionError("identidad DEMO multiinstrumento no verificada")
    return account, terminal


def now_utc():
    if not callable(config.MULTI_DEMO_CLOCK):
        raise ValueError("falta reloj UTC verificado para DEMO multiinstrumento")
    stamp = calendar_utc(config.MULTI_DEMO_CLOCK())
    if abs((datetime.now(timezone.utc) - stamp).total_seconds()) > 5:
        raise ValueError("la referencia UTC no está vigente")
    return stamp


def execution_gate(*, entry=True, refresh=False):
    validate_configuration()
    config.MULTI_DEMO_ENTRY_GATE(entry=entry, refresh=refresh)


@contextmanager
def run_guard():
    """Single manager for the journal, pending files and account exposure."""
    global _RUN_GUARD
    validate_configuration()
    if _RUN_GUARD is not None:
        raise PermissionError("ya existe un gestor multiinstrumento local")
    path = Path(config.MULTI_DEMO_JOURNAL)
    with closing(sqlite3.connect(path.with_suffix(".lock.sqlite3"), timeout=0)) as guard:
        guard.execute("BEGIN IMMEDIATE")
        _RUN_GUARD = path
        try:
            yield
        finally:
            _RUN_GUARD = None
            guard.rollback()


@contextmanager
def _journal():
    path = Path(config.MULTI_DEMO_JOURNAL)
    if _RUN_GUARD != path:
        raise PermissionError("falta exclusión del gestor multiinstrumento")
    with closing(sqlite3.connect(path, timeout=0)) as db, db:
        db.execute("PRAGMA synchronous=FULL")
        db.execute("""CREATE TABLE IF NOT EXISTS attempts (
            symbol TEXT NOT NULL, candle TEXT NOT NULL, phase TEXT NOT NULL,
            PRIMARY KEY (symbol, candle)
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS stop_requests (
            position_id INTEGER PRIMARY KEY, sl REAL NOT NULL, tp REAL NOT NULL
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS last_fills (
            symbol TEXT NOT NULL, direction TEXT NOT NULL, fill TEXT NOT NULL,
            PRIMARY KEY (symbol, direction)
        )""")
        yield db


def unresolved_attempt():
    with _journal() as db:
        return _has_pending(db)


def unresolved_on_disk():
    path = Path(config.MULTI_DEMO_JOURNAL)
    try:
        path.stat()
    except FileNotFoundError:
        return False
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        tables = {name for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "attempts" not in tables:
            raise ValueError("registro_de_intentos_no_verificado")
        if "stop_requests" in tables:
            return _has_pending(db)
        return db.execute("SELECT 1 FROM attempts WHERE phase='reserved'").fetchone() is not None


def _has_pending(db):
    return db.execute("""
        SELECT 1 FROM attempts WHERE phase='reserved'
        UNION ALL SELECT 1 FROM stop_requests LIMIT 1
    """).fetchone() is not None


def pending_stop(position_id):
    with _journal() as db:
        return db.execute("SELECT sl, tp FROM stop_requests WHERE position_id=?", (position_id,)).fetchone()


def reserve_stop(position_id, sl, tp):
    with _journal() as db:
        db.execute("INSERT INTO stop_requests VALUES (?, ?, ?)", (position_id, sl, tp))


def settle_stop(position_id):
    with _journal() as db:
        db.execute("DELETE FROM stop_requests WHERE position_id=?", (position_id,))


def reconcile_stops(positions):
    with _journal() as db:
        for position in positions:
            db.execute("DELETE FROM stop_requests WHERE position_id=? AND sl=? AND tp=?",
                       (position.identifier, position.sl, position.tp))


def _key(candle):
    return calendar_utc(candle).astimezone(timezone.utc).isoformat()


def latest_closed_m15(now):
    now = calendar_utc(now).astimezone(timezone.utc)
    return now.replace(minute=now.minute // 15 * 15, second=0, microsecond=0) - timedelta(minutes=15)


def eligible_signal(symbol, candle, now):
    profile = config.MULTI_DEMO_SYMBOLS.get(symbol, {})
    if profile.get("analyze") is not True or profile.get("entries") is not True:
        raise PermissionError("entradas sin autorización para este símbolo")
    # No policy of time-based closure has been approved for this profile.
    if profile.get("duration_hours") is not None:
        raise PermissionError("política de duración sin autorización para este perfil")
    if calendar_utc(candle) != latest_closed_m15(now):
        raise ValueError("la señal no pertenece a la última vela M15 cerrada")
    with _journal() as db:
        if _has_pending(db) or db.execute("SELECT 1 FROM attempts WHERE symbol=? AND candle=?",
                                         (symbol, _key(candle))).fetchone():
            raise PermissionError("intento previo pendiente o vela ya reservada")
    return profile


def reserve_attempt(symbol, candle):
    with _journal() as db:
        db.execute("INSERT INTO attempts VALUES (?, ?, 'reserved')", (symbol, _key(candle)))


def settle_attempt(symbol, candle, *, direction=None, fill=None):
    with _journal() as db:
        if db.execute("UPDATE attempts SET phase='settled' WHERE symbol=? AND candle=? AND phase IN ('reserved', 'settled')",
                      (symbol, _key(candle))).rowcount != 1:
            raise ValueError("reserva multiinstrumento no reconciliada")
        if direction is not None and fill is not None:
            db.execute("""INSERT INTO last_fills VALUES (?, ?, ?)
                ON CONFLICT(symbol, direction) DO UPDATE SET fill=max(fill, excluded.fill)""",
                (symbol, direction, _key(fill)))


def last_fill(symbol, direction):
    with _journal() as db:
        row = db.execute("SELECT fill FROM last_fills WHERE symbol=? AND direction=?",
                         (symbol, direction)).fetchone()
    return calendar_utc(row[0]) if row else None


def _history_clock(checked_at):
    return HistoryClock(config.MULTI_DEMO_DEAL_CLOCK, checked_at, server=SERVER,
                        namespace=config.ACCOUNT_STATE_NAMESPACE)


def deal_clock(start, end, *, checked_at):
    clock = _history_clock(checked_at)
    clock.windows(start, end)
    return clock


def daily_trading_deals(api, start, now):
    yield from _history_clock(now).trading_deals(api, start, now)


def exposure_snapshot(positions):
    """Exclude fast-changing quote and P/L fields from identity comparison."""
    return sorted((p.ticket, p.identifier, p.symbol, p.type, p.magic,
                   p.volume, p.price_open, p.sl, p.tp) for p in positions)


def market_plan(api, profile, symbol, info, tick, now, costs):
    if (info.name != symbol or not info.visible or not info.select
            or info.order_mode & 49 != 49 or not info.filling_mode & 3):
        raise ValueError("el contrato no corresponde al símbolo configurado")
    if not all(type(getattr(info, field, None)) is int and getattr(info, field) >= 0
               for field in ("trade_stops_level", "trade_freeze_level")):
        raise ValueError("límites de SL/TP sin especificación vigente")
    calendar = load_dated_calendar(profile.get("calendar"), now, server=SERVER, symbol=symbol)
    for side in ("BUY", "SELL"):
        swap_reserve_details(costs, "USD", side)
    funded, delay = plan_position(calendar, now, timedelta(hours=float(costs["swap_horizon_hours"])),
                                  FILL_WINDOW, SESSION_BUFFER)
    check_swap(api, profile, symbol, info, tick, now, funded, costs)
    events = dated_rollovers(calendar["rollovers_utc"], now, funded, include_start=True)
    if (events["event_count"] > costs["swap_rollovers_covered"]
            or events["weighted_units"] + delay > costs["swap_rollover_units_covered"]):
        raise ValueError("rollovers o retraso fuera de cobertura")
    deal_clock(now.replace(hour=0, minute=0, second=0, microsecond=0), now + FILL_WINDOW, checked_at=now)
    return {"funded_until_utc": funded.isoformat(), "planned_at_utc": now.isoformat(),
            "rollovers_utc": [[e["utc"], e["units"]] for e in events["events"]]}


def check_swap(api, profile, symbol, info, tick, now, funded, costs):
    terms = profile.get("swap_snapshot") or {}
    if (info is None or info.name != symbol or not terms.get("source")
            or not calendar_utc(terms.get("as_of_utc")) <= now
            < calendar_utc(terms.get("as_of_utc")) + timedelta(hours=24)
            or funded > calendar_utc(terms.get("valid_until_utc"))
            or getattr(info, "swap_mode", None) != terms.get("mode")
            or getattr(info, "swap_rollover3days", None) != terms.get("triple_day")):
        raise ValueError("modo, vigencia o calendario de swap sin confirmar")
    # MT5 mode 5 = SYMBOL_SWAP_MODE_CURRENCY_PROFIT. The BTCUSD contract
    # observed on ICMarketsSC-Demo reports currency_profit=USD and one BTC
    # per lot. A swap rate in this mode is money in profit currency PER LOT;
    # it is not points and must not be passed to the points converter.
    # Require separately attested contract units in the dated snapshot.
    if info.swap_mode == api.SYMBOL_SWAP_MODE_POINTS:
        mode = "points"
    elif symbol == "BTCUSD" and info.swap_mode == 5:
        contract_size = getattr(info, "trade_contract_size", None)
        if (getattr(info, "currency_profit", None) != "USD"
                or terms.get("currency_profit") != "USD"
                or terms.get("swap_amount_unit") != "USD_per_lot_per_rollover"
                or type(contract_size) not in (int, float)
                or not math.isfinite(contract_size) or contract_size <= 0
                or type(terms.get("contract_size")) not in (int, float)
                or terms["contract_size"] != contract_size):
            raise ValueError("BTCUSD: divisa, contrato o unidad monetaria de swap sin acreditar")
        mode = "profit_currency_usd"
    else:
        raise ValueError("modo de financiación sin modelo monetario verificado")
    for side, rate in (("BUY", info.swap_long), ("SELL", info.swap_short)):
        if not math.isfinite(rate) or rate != terms.get(side):
            raise ValueError(f"cambió la tasa de swap {side}")
        if mode == "profit_currency_usd":
            # Currency-profit mode already expresses the debit per lot in USD.
            swap = rate
        else:
            # Existing points-mode calculation is unchanged.
            price = tick.ask if side == "BUY" else tick.bid
            swap = value_swap_in_account_currency(
                api, symbol=symbol, direction=side, raw_value=rate, swap_mode=mode,
                account_currency="USD", reference_price=price, point=info.point,
                reference_volume=info.volume_min,
            )
        if swap_debit_only(swap) > costs["swap_worst_case_debit_per_rollover_by_direction"][side] + 1e-9:
            raise ValueError(f"reserva monetaria insuficiente para swap {side}")


def _opening_deals(api, deals, identifier, symbol, order, side, magic, *, allow_exit=False):
    if not order or not identifier:
        raise ValueError("orden o identificador de posición ausente")
    if not deals:
        raise ValueError("historial de posición indisponible")
    opening = []
    exits = []
    seen = set()
    for deal in deals:
        if deal.type not in (api.DEAL_TYPE_BUY, api.DEAL_TYPE_SELL):
            continue
        if (deal.position_id != identifier or deal.symbol != symbol or deal.ticket in seen
                or not math.isfinite(deal.volume) or deal.volume <= 0):
            raise ValueError("historial de la posición incoherente")
        seen.add(deal.ticket)
        if allow_exit and deal.entry == api.DEAL_ENTRY_OUT and deal.type != side:
            exits.append(deal)
        elif deal.order == order and deal.magic == magic and deal.entry == api.DEAL_ENTRY_IN and deal.type == side:
            opening.append(deal)
        else:
            raise ValueError("posición mezclada o modificada por otra orden")
    if not opening:
        raise ValueError("no hay apertura identificada")
    return opening, exits


def opening_identity(api, position, order, magic, *, allow_exit=False):
    """Require authoritative opening deals, including their position ID."""
    identifier = int(getattr(position, "identifier", 0) or 0)
    side = api.DEAL_TYPE_BUY if position.type == api.POSITION_TYPE_BUY else api.DEAL_TYPE_SELL
    deals = api.history_deals_get(position=identifier)
    opening, exits = _opening_deals(api, deals, identifier, position.symbol, order, side, magic,
                                    allow_exit=allow_exit)
    if not math.isclose(sum(d.volume for d in opening) - sum(d.volume for d in exits),
                        position.volume, abs_tol=1e-9):
        raise ValueError("volumen de apertura sin conciliar")
    return identifier, min(opening, key=raw_deal_time)


def confirm_fill(api, position, order, magic, plan, costs, now):
    identifier, first = opening_identity(api, position, order, magic)
    planned = calendar_utc(plan["planned_at_utc"])
    clock = deal_clock(planned - timedelta(seconds=1), now + timedelta(seconds=1), checked_at=now)
    fill = clock.normalize(first)
    if not planned - timedelta(seconds=1) <= fill <= min(now + timedelta(seconds=1), planned + FILL_WINDOW):
        raise ValueError("hora del primer fill sin conciliar")
    return {**plan, "position_id": identifier, "order": order, "fill_utc": fill.isoformat(),
            "raw_fill_msc": first.time_msc, "costs": costs, "symbol": position.symbol,
            "direction": "BUY" if position.type == api.POSITION_TYPE_BUY else "SELL"}


def closed_position(api, ownership, deals, magic, now):
    side = api.DEAL_TYPE_BUY if ownership["direction"] == "BUY" else api.DEAL_TYPE_SELL
    opening, exits = _opening_deals(api, deals, ownership["position_id"], ownership["symbol"],
                                   ownership["order"], side, magic, allow_exit=True)
    if (not exits or min(opening, key=raw_deal_time).time_msc != ownership["raw_fill_msc"]
            or not math.isclose(sum(d.volume for d in opening), sum(d.volume for d in exits), abs_tol=1e-9)):
        raise ValueError("cierre incompleto o no atribuible")
    clock = _history_clock(now)
    normalized_exits = [(clock.normalize(deal), deal) for deal in exits]
    fill = calendar_utc(ownership["fill_utc"])
    if any(not fill <= when <= now for when, _ in normalized_exits):
        raise ValueError("hora de cierre no reconciliada")
    closed, last = max(normalized_exits, key=lambda item: (item[0], item[1].ticket))
    return last, closed

