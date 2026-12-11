"""Explicitly authorized, supervised one-entry GBPUSD DEMO session."""

import argparse
import asyncio
import json
import logging
import math
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_CEILING
from pathlib import Path

import config
from conservative_risk import swap_debit_only, value_swap_in_account_currency
from demo_time_limit import (
    Authorization, Blocked, HORIZON, OBSERVED_DEAL_OFFSETS, SERVER, SYMBOL,
    TRIAL_CLOSE_BUFFER, TRIAL_FILL_COVERAGE, TimeLimit,
)
from demo_sessions import calendar_until, load_dated_calendar, plan_position, session_kind


VOLUME = 0.01
SLIPPAGE_POINTS = 20
FEE_ALLOWANCE_PER_LOT_SIDE = 10.0
SCHEDULE = dict(timezone_name="America/New_York", rollover_hour=17, rollover_minute=0,
                weekdays=[0, 1, 2, 3, 4], triple_weekday=2)
MARKET_AND_PROTECTION = 1 | 16 | 32  # SYMBOL_ORDER_MARKET, SYMBOL_ORDER_SL, SYMBOL_ORDER_TP
logger = logging.getLogger(__name__)


def verified_utc(reference, *, wall=time.time, monotonic=time.monotonic):
    rtt = float(reference["round_trip_seconds"])
    epoch = float(reference["estimated_epoch_at_receipt"])
    origin = float(reference["mono_at_receipt"])
    if not (math.isfinite(epoch) and 0 <= rtt <= 0.5 and 0 <= monotonic() - origin <= 3):
        raise Blocked("referencia UTC ausente, antigua o imprecisa")

    def now():
        elapsed = monotonic() - origin
        current = wall()
        if not (elapsed >= 0 and abs(current - (epoch + elapsed)) <= 0.75):
            raise Blocked("UTC de Windows diverge de la referencia independiente")
        return datetime.fromtimestamp(current, timezone.utc)

    now()
    return now


def detached_profile(api, cfg, clock, market, *, recovery_state=None):
    """Read-only technical checks. Return only the isolated runtime settings."""
    now = clock()
    session_kind(market, now)
    end = calendar_until(market)
    entry_until = end - HORIZON - TRIAL_FILL_COVERAGE - TRIAL_CLOSE_BUFFER
    if recovery_state is None:
        plan_position(market, now, HORIZON, TRIAL_FILL_COVERAGE, TRIAL_CLOSE_BUFFER)
    if (cfg.TRADING_MODE != "signals" or cfg.ALLOW_REAL_TRADING is not False
            or cfg.ENABLE_CONSERVATIVE_RISK is not False or cfg.ENABLE_DEMO_TIME_LIMIT is not False
            or cfg.EXPECTED_SERVER != SERVER or cfg.TIMEFRAME != "15m" or cfg.RISK_PER_TRADE_PCT != 0.25
            or cfg.DEMO_TEST_MAX_OPEN_POSITIONS != 1 or cfg.MAX_DEVIATION_POINTS > SLIPPAGE_POINTS):
        raise Blocked("configuración base del ensayo DEMO no vigente")
    login, previous = cfg.EXPECTED_ACCOUNT_LOGIN, cfg.PREVIOUS_DEMO_ACCOUNT_LOGIN
    namespace = cfg.ACCOUNT_STATE_NAMESPACE
    if not namespace or namespace != cfg.account_state_namespace(SERVER, login):
        raise Blocked("namespace DEMO no verificado")
    auth = Authorization(True, "demo", False, True, login, previous, SERVER, namespace, namespace, cfg.BOT_MAGIC)
    gate = TimeLimit(api, auth, cfg.DEMO_TIME_LIMIT_STATE_FILE, {}, None, None, 0, now=clock)
    account = gate.account()
    if account.margin_mode != api.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING:
        raise Blocked("este ensayo exige hedging para el cierre por ticket")
    positions, orders = api.positions_get(), api.orders_get()
    if positions is None or orders is None or orders:
        raise Blocked("exposición no comprobable u órdenes pendientes")
    if recovery_state is None and positions:
        raise Blocked("la primera prueba requiere cuenta sin posiciones")
    if recovery_state is not None:
        ticket = recovery_state.get("position_ticket") or recovery_state.get("time_limit_position_candidate")
        if (recovery_state.get("time_limit_namespace") != namespace or recovery_state.get("symbol") != SYMBOL
                or not ticket or any(p.ticket != ticket or p.symbol != SYMBOL for p in positions)):
            raise Blocked("la exposición no coincide con el intento persistido")
    if recovery_state is not None:
        return (dict(deal_clock=recovery_state["time_limit_deal_clock"], market=market,
                     swap=recovery_state["time_limit_swap_terms"], pilot_volume=VOLUME),
                recovery_state["time_limit_costs"], entry_until)

    from mt5_data import calibrate_live_tick_timestamp

    info = api.symbol_info(SYMBOL)
    tick = api.symbol_info_tick(SYMBOL)
    quote = calibrate_live_tick_timestamp(tick, clock(), SYMBOL, SERVER)
    if not quote or not -1 <= quote["age_seconds"] <= 5:
        raise Blocked("cotización GBPUSD no utilizable")
    if (info is None or info.name != SYMBOL or not info.select or info.currency_profit != "USD"
            or info.trade_mode != api.SYMBOL_TRADE_MODE_FULL
            or info.order_mode & MARKET_AND_PROTECTION != MARKET_AND_PROTECTION or not info.filling_mode & 3
            or info.volume_min != VOLUME or info.volume_step != VOLUME
            or info.swap_mode != 1 or info.swap_rollover3days != 3):
        raise Blocked("GBPUSD no confirma volumen, ejecución, SL/TP o modo de swap esperado")
    if not (math.isfinite(account.equity) and account.equity > 0 and math.isfinite(account.margin_free)):
        raise Blocked("equity o margen libre no verificables")
    debits = {}
    for side, action, price, rate in (
        ("BUY", api.ORDER_TYPE_BUY, tick.ask, info.swap_long),
        ("SELL", api.ORDER_TYPE_SELL, tick.bid, info.swap_short),
    ):
        margin = api.order_calc_margin(action, SYMBOL, VOLUME, price)
        if margin is None or not math.isfinite(margin) or not 0 < margin <= account.margin_free:
            raise Blocked(f"margen insuficiente o no verificable para {side} de 0,01")
        debit = swap_debit_only(value_swap_in_account_currency(
            api, symbol=SYMBOL, direction=side, raw_value=rate, swap_mode="points",
            account_currency="USD", reference_price=price, point=info.point,
        ))
        debits[side] = max(1.0, debit * 2)
    reserve = {side: float((Decimal(str(debit)) * 3).to_integral_value(rounding=ROUND_CEILING))
               for side, debit in debits.items()}  # whole USD/lot, or cents at fixed 0.01 lot
    observed = clock().isoformat()
    validity = dict(valid_from_utc=(now - timedelta(seconds=3)).isoformat(), valid_until_utc=end.isoformat())
    evidence = dict(
        deal_clock=dict(validity, source="deal conciliado contra el intervalo del envío con UTC contrastado",
                        offset_candidates_hours=OBSERVED_DEAL_OFFSETS),
        market=market, pilot_volume=VOLUME,
        swap=dict(validity, source="especificación MT5 GBPUSD al arrancar", BUY=info.swap_long,
                  SELL=info.swap_short, triple_day_mt5=3, schedule=SCHEDULE, dated_calendar_trial=True),
    )
    costs = dict(
        currency="USD", commission_entry_per_lot=0.0, commission_exit_per_lot=0.0,
        fee_entry_per_lot=FEE_ALLOWANCE_PER_LOT_SIDE, fee_exit_per_lot=FEE_ALLOWANCE_PER_LOT_SIDE,
        execution_cost_source="Standard publicada; provisión DEMO hipotética de fees USD 0,10 por lado a 0,01",
        execution_cost_as_of_utc=observed, swap_currency="USD", swap_reserve_by_direction=reserve,
        swap_worst_case_debit_per_rollover_by_direction=debits, swap_rollovers_covered=1,
        swap_rollover_units_covered=3, swap_horizon_hours=12, swap_triple_rollover_included=True,
        swap_rollover_timezone=SCHEDULE["timezone_name"], swap_rollover_hour=SCHEDULE["rollover_hour"],
        swap_rollover_minute=SCHEDULE["rollover_minute"], swap_rollover_weekdays=SCHEDULE["weekdays"],
        swap_triple_rollover_weekday=SCHEDULE["triple_weekday"],
        swap_reserve_source="dos veces el débito observado por unidad; reserva de tres unidades",
        swap_reserve_as_of_utc=observed,
    )
    return evidence, costs, entry_until


def run_local(args):
    if args.authorize_virtual_demo is not True:
        raise Blocked("falta la autorización explícita de la prueba virtual")
    calendar = json.loads(Path(args.calendar_path).read_text(encoding="utf-8-sig"))
    import MetaTrader5 as mt5
    from backtesting.diagnostics.mt5_existing_terminal import guarded_terminal
    from backtesting.diagnostics.tarea50_tick_compare import query_independent_utc

    # Config imported by other modules still has all orders disabled here.
    import order_manager

    if config.TRADING_MODE != "signals" or config.ALLOW_REAL_TRADING is not False:
        raise Blocked("se exige arrancar desde la configuración segura")
    claimed = order_manager.demo_test_entry_locked()
    if claimed != args.recover:
        raise Blocked("intento ya reservado; usar solo recuperación" if claimed else "no hay intento para recuperar")
    if not claimed and (order_manager.conservative_risk_locked() or order_manager.get_pending_orders()):
        raise Blocked("latch de riesgo u orden previa activa")
    recovery = order_manager.get_demo_test_state() if claimed else None
    if recovery is not None and recovery.get("status") in {"closed", "rejected", "pre_send_safety_unverified"}:
        raise Blocked("el intento ya terminó; conserva su bloqueo")
    reference = query_independent_utc()
    clock = verified_utc(reference)
    calendar = load_dated_calendar(calendar, clock(), server=SERVER, symbol=SYMBOL)

    with guarded_terminal(args.pid, args.terminal_path, args.started) as require_running:
        def connect_existing():
            require_running()
            terminal = mt5.terminal_info()
            if terminal is None or not terminal.connected:
                if not mt5.initialize(path=args.terminal_path, timeout=10_000):
                    raise Blocked(f"conexión MT5 no disponible, código {mt5.last_error()[0]}")
            require_running()

        try:
            connect_existing()
            evidence, costs, entry_until = detached_profile(mt5, config, clock, calendar, recovery_state=recovery)
            if not claimed:
                evidence["deal_clock"]["utc_reference"] = {key: reference[key] for key in (
                    "source", "estimated_utc_at_receipt", "round_trip_seconds",
                )}
            settings = dict(
                TRADING_MODE="demo", ENABLE_CONSERVATIVE_RISK=True, ENABLE_DEMO_TIME_LIMIT=True,
                DEMO_TIME_LIMIT_AUTHORIZED_NAMESPACE=config.ACCOUNT_STATE_NAMESPACE,
                DEMO_TIME_LIMIT_EVIDENCE=evidence, DEMO_TIME_LIMIT_NOW=clock,
                CONSERVATIVE_RISK_EXECUTION_COSTS={SYMBOL: costs},
                CONSERVATIVE_RISK_ENTRY_SLIPPAGE_POINTS={SYMBOL: SLIPPAGE_POINTS},
                CONSERVATIVE_RISK_STOP_SLIPPAGE_POINTS={SYMBOL: SLIPPAGE_POINTS},
                PAIRS=[SYMBOL],
            )
            for name, value in settings.items():
                setattr(config, name, value)
                if hasattr(order_manager, name):
                    setattr(order_manager, name, value)
            import main

            main.connect_mt5 = connect_existing
            logger.info("GBPUSD DEMO virtual, 0,01 lote, presupuesto 0,25 %%; límite de entrada UTC %s",
                        entry_until.isoformat())
            asyncio.run(main.run(entry_until_utc=entry_until))
        finally:
            mt5.shutdown()


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--authorize-virtual-demo", action="store_true", required=True)
    parser.add_argument("--calendar-path", required=True)
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--started", type=int, required=True)
    parser.add_argument("--terminal-path", required=True)
    parser.add_argument("--recover", action="store_true")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        run_local(parser.parse_args())
    except KeyboardInterrupt:
        logger.info("Sesión DEMO detenida por el supervisor")
    except (OSError, RuntimeError, AttributeError, KeyError, TypeError, ValueError) as exc:
        logger.error("Ensayo DEMO detenido: %s", exc)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(cli())
