import asyncio
import csv
import json
import logging
import math
import os
import time
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone

import MetaTrader5 as mt5
import multi_demo
from csv_storage import SIGNAL_COLUMNS, ensure_csv_schema

try:
    import winsound
except ImportError:  # Permite análisis y pruebas también fuera de Windows.
    winsound = None

from config import (
    ENABLE_MULTI_DEMO,
    BOT_MAGIC,
    CANDLES,
    ENABLE_CONSERVATIVE_RISK,
    ENABLE_DEMO_TIME_LIMIT,
    MAX_SPREAD,
    SIGNAL_STATE_FILE,
    STRATEGY_CONFIG,
    TIMEFRAME,
    TRADING_MODE,
    _account_state_path,
)
from mt5_data import TIMEFRAME_MAP, connect_mt5, get_mt5_dataframe
from indicators import add_indicators
from strategy import generate_signal
from trade_manager import (
    add_trade,
    check_trades,
    has_open_trade,
    open_trades,
    restore_open_positions,
)
from order_manager import (
    broker_response_snapshot,
    demo_test_entry_locked,
    finalize_order,
    get_demo_test_state,
    has_mt5_position,
    has_pending_order,
    monitor_swap_reserve,
    monitor_demo_time_limit,
    demo_time_limit_pending,
    reconcile_demo_test_state,
    send_order,
    verified_multi_position,
    trading_authorized,
    verified_demo_managed_position,
    verify_demo_startup_state,
)
from break_even import check_break_even
from trailing_stop import check_trailing_stop


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("forexbot")
SIGNALS_FILE = _account_state_path("signals.csv")
POSITION_POLL_SECONDS = 5

last_signal_time = {}
last_executed_signal = {}
_last_loop_error = {}


def _load_signal_state():
    if not os.path.exists(SIGNAL_STATE_FILE):
        return {}
    try:
        with open(SIGNAL_STATE_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)
        if not isinstance(data, dict):
            raise ValueError("signal_state.json debe contener un objeto JSON")
        return data
    except (OSError, ValueError, json.JSONDecodeError):
        logger.exception("No se pudo cargar signal_state.json; se continuará sin estado previo")
        return {}


last_signal_time.update(_load_signal_state())


def _save_signal_state():
    temporary = f"{SIGNAL_STATE_FILE}.tmp"
    with open(temporary, "w", encoding="utf-8") as file:
        json.dump(last_signal_time, file, indent=2, sort_keys=True)
        file.flush()
        os.fsync(file.fileno())
    os.replace(temporary, SIGNAL_STATE_FILE)


def _ensure_csv_header():
    ensure_csv_schema(SIGNALS_FILE, SIGNAL_COLUMNS)


_ensure_csv_header()


def save_signal_status(signal, pair, estado):
    now = datetime.now(timezone.utc)
    with open(SIGNALS_FILE, "a", newline="", encoding="utf-8") as file:
        csv.writer(file).writerow([
            now.strftime("%Y-%m-%d"),
            now.strftime("%H:%M:%S+00:00"),
            pair,
            signal.get("signal"),
            signal.get("entry"),
            signal.get("sl"),
            signal.get("tp"),
            signal.get("confidence"),
            signal.get("adx"),
            signal.get("rsi"),
            signal.get("score"),
            signal.get("ema20"),
            signal.get("ema50"),
            signal.get("macd"),
            signal.get("macd_signal"),
            signal.get("atr"),
            signal.get("distancia_ema20"),
            signal.get("spread"),
            estado,
            signal.get("legacy_extra", ""),
        ])


def cooldown_activo(pair, signal_type, now=None):
    minutes = STRATEGY_CONFIG.get(pair, {}).get("COOLDOWN_MINUTES", 0)
    last_time = last_executed_signal.get((pair, signal_type))
    if ENABLE_MULTI_DEMO and TRADING_MODE == "demo" and minutes > 0:
        settled = multi_demo.last_fill(pair, signal_type)
        if settled is not None and (last_time is None or settled > last_time):
            last_time = settled
    if minutes <= 0 or last_time is None:
        return False, 0
    now = now or datetime.now(timezone.utc)
    if last_time.tzinfo is None:
        last_time = last_time.replace(tzinfo=timezone.utc)
    remaining = timedelta(minutes=minutes) - (now - last_time)
    return (True, remaining.total_seconds() / 60) if remaining.total_seconds() > 0 else (False, 0)


async def wait_next_candle(stop_requested=None):
    interval = {
        mt5.TIMEFRAME_M1: 60,
        mt5.TIMEFRAME_M5: 300,
        mt5.TIMEFRAME_M15: 900,
        mt5.TIMEFRAME_M30: 1800,
        mt5.TIMEFRAME_H1: 3600,
        mt5.TIMEFRAME_H4: 14400,
        mt5.TIMEFRAME_D1: 86400,
    }.get(TIMEFRAME_MAP[TIMEFRAME])
    if interval is None:
        raise ValueError(f"No hay un intervalo para TIMEFRAME={TIMEFRAME}")
    now = datetime.now(timezone.utc).timestamp()
    wait_seconds = (math.floor(now / interval) + 1) * interval - now + 2
    deadline = time.monotonic() + max(1, wait_seconds)
    while (remaining := deadline - time.monotonic()) > 0:
        if stop_requested and stop_requested():
            return
        await asyncio.sleep(min(remaining, POSITION_POLL_SECONDS) if stop_requested else remaining)


def _record_analyzed_candle(pair, candle_time):
    key = f"{pair}_{TIMEFRAME}"
    value = candle_time.isoformat()
    if last_signal_time.get(key) == value:
        return False
    last_signal_time[key] = value
    _save_signal_state()
    return True


def _opening_time(position, outcome):
    if ENABLE_MULTI_DEMO:
        return datetime.fromisoformat(outcome.conservative_risk["multi_demo"]["fill_utc"])
    if ENABLE_DEMO_TIME_LIMIT:
        return datetime.fromisoformat(get_demo_test_state()["confirmed_fill_utc"])
    return datetime.fromtimestamp(position.time, tz=timezone.utc)


async def analyze_pair(pair, candle_expected=None):
    try:
        df = get_mt5_dataframe(pair, TIMEFRAME, CANDLES, select_symbol=False)
        if df is None or len(df) < 100:
            logger.warning("%s: menos de 100 velas válidas; análisis omitido", pair)
            return
        candle_time = df.index[-2]
        if candle_expected is not None and candle_time != candle_expected:
            logger.warning("%s: el último cierre no coincide con el ciclo M15", pair)
            return
        df = add_indicators(df)
        if not _record_analyzed_candle(pair, candle_time):
            logger.debug("%s: la vela %s ya se analizó", pair, candle_time)
            return

        signal = generate_signal(df, pair)
        if signal is None:
            return

        if TRADING_MODE == "demo" and demo_test_entry_locked():
            logger.info("%s: entrada bloqueada; la prueba DEMO ya consumió su único intento", pair)
            save_signal_status(signal, pair, "DEMO_PRUEBA_BLOQUEADA")
            return

        if has_pending_order(pair):
            logger.error("%s: señal bloqueada por una orden previa de resultado incierto", pair)
            save_signal_status(signal, pair, "ORDEN_INCIERTA_BLOQUEADA")
            return
        # positions_get None se trata como ocupación/desconocido para evitar
        # abrir otra exposición cuando MT5 no confirma que el símbolo esté libre.
        if has_mt5_position(pair) or has_open_trade(pair):
            logger.info("%s: señal omitida; el símbolo ya tiene una posición o estado abierto", pair)
            save_signal_status(signal, pair, "POSICION_ABIERTA")
            return

        signal["pair"] = pair
        signal_type = signal["signal"]
        blocked, remaining = cooldown_activo(pair, signal_type)
        if blocked:
            logger.info("%s %s omitida por cooldown (%.1f minutos)", pair, signal_type, remaining)
            save_signal_status(signal, pair, "BLOQUEADA_COOLDOWN")
            return

        tick = mt5.symbol_info_tick(pair)
        if tick is None:
            logger.warning("%s: no se pudo obtener tick para validar spread", pair)
            save_signal_status(signal, pair, "ERROR_TICK")
            return
        spread = float(tick.ask) - float(tick.bid)
        signal["spread"] = spread
        max_spread = MAX_SPREAD.get(pair)
        if not math.isfinite(spread) or spread < 0 or (max_spread is not None and spread > max_spread):
            logger.info("%s: spread fuera de rango (%.8f)", pair, spread)
            save_signal_status(signal, pair, "SPREAD_ALTO")
            return

        logger.info(
            "%s %s: entrada señal=%.8f SL=%.8f TP=%.8f score=%s",
            pair, signal_type, signal["entry"], signal["sl"], signal["tp"], signal["score"],
        )
        if winsound is not None:
            try:
                winsound.Beep(1800, 400)
            except RuntimeError:
                logger.debug("No se pudo reproducir el aviso de sonido")

        if TRADING_MODE == "signals":
            save_signal_status(signal, pair, "SEÑAL_GENERADA")
            return
        if TRADING_MODE not in ("demo", "real"):
            raise ValueError("TRADING_MODE debe ser signals, demo o real")

        outcome = send_order(pair, signal_type, signal["sl"], signal["tp"], candle_utc=candle_time)
        if ENABLE_MULTI_DEMO and outcome.conservative_risk:
            logger.info("%s cálculo conservador %s", pair, json.dumps(outcome.conservative_risk, sort_keys=True))
        broker_response = broker_response_snapshot(outcome.result)
        if broker_response is not None:
            logger.info("%s: respuesta del bróker: %s", pair, json.dumps(broker_response, sort_keys=True))
        emergency_response = broker_response_snapshot(outcome.emergency_result)
        if emergency_response is not None:
            logger.error("%s: respuesta del cierre de emergencia: %s", pair, json.dumps(emergency_response, sort_keys=True))
        if outcome.status in ("rejected", "blocked"):
            logger.warning("%s: orden no enviada: %s", pair, outcome.message)
            save_signal_status(signal, pair, f"ORDEN_RECHAZADA_{outcome.message[:60]}")
            return
        if outcome.status == "uncertain":
            logger.error("%s: resultado incierto; símbolo bloqueado sin reenvío automático", pair)
            position = outcome.position
            proven = (outcome.conservative_risk or {}).get("multi_demo")
            if position is not None and outcome.initial_risk and (not ENABLE_MULTI_DEMO or proven):
                planned = outcome.request or {}
                actual_sl = float(getattr(position, "sl", 0) or planned.get("sl", 0) or 0)
                actual_tp = float(getattr(position, "tp", 0) or planned.get("tp", 0) or 0)
                signal.update({
                    "position_ticket": position.ticket,
                    "entry": float(position.price_open),
                    "sl_initial": actual_sl,
                    "tp_initial": actual_tp,
                    "initial_risk": float(outcome.initial_risk),
                    "open_time": _opening_time(position, outcome),
                    "max_profit": 0.0,
                    "max_profit_R": 0.0,
                    "max_price": float(position.price_open),
                    "min_price": float(position.price_open),
                    "last_sl": float(getattr(position, "sl", 0) or 0),
                    "last_tp": float(getattr(position, "tp", 0) or 0),
                    "conservative_risk": outcome.conservative_risk,
                })
                if add_trade(signal):
                    state = "EJECUTADA_PROTECCION_PENDIENTE" if not position.sl or not position.tp else "EJECUTADA_RESULTADO_INCIERTO"
                    logger.critical("%s ticket=%s: posición activa en seguimiento; revisar estado MT5 antes de desbloquear", pair, position.ticket)
                    if outcome.protection_confirmed is False:
                        if ENABLE_CONSERVATIVE_RISK:
                            logger.critical(
                                "%s ticket=%s: SL/TP no confirmados; nuevas entradas bloqueadas y se requiere intervención manual",
                                pair, position.ticket,
                            )
                        else:
                            logger.critical(
                                "%s ticket=%s: SL/TP no confirmados; cierre de emergencia: %s",
                                pair, position.ticket, outcome.message,
                            )
                    save_signal_status(signal, pair, state)
                    return
            save_signal_status(signal, pair, "ORDEN_INCIERTA")
            return

        position = outcome.position
        if position is None:
            logger.error("%s: MT5 no devolvió una posición confirmada", pair)
            save_signal_status(signal, pair, "ORDEN_INCIERTA")
            return

        signal.update({
            "position_ticket": position.ticket,
            "entry": float(position.price_open),
            "sl_initial": float(position.sl),
            "tp_initial": float(position.tp),
            "initial_risk": float(outcome.initial_risk),
            "open_time": _opening_time(position, outcome),
            "max_profit": 0.0,
            "max_profit_R": 0.0,
            "max_price": float(position.price_open),
            "min_price": float(position.price_open),
            "last_sl": float(position.sl),
            "last_tp": float(position.tp),
            "conservative_risk": outcome.conservative_risk,
        })
        if not add_trade(signal):
            logger.critical("%s ticket=%s: riesgo no persistido; orden incierta queda bloqueada", pair, position.ticket)
            save_signal_status(signal, pair, "EJECUTADA_ESTADO_NO_PERSISTIDO")
            return
        finalize_order(pair, position.ticket)
        last_executed_signal[(pair, signal_type)] = datetime.now(timezone.utc)
        save_signal_status(signal, pair, "EJECUTADA_PARCIAL" if outcome.status == "partial" else "EJECUTADA")
        logger.info("%s %s confirmada; ticket=%s volumen=%s", pair, signal_type, position.ticket, outcome.volume)
    except Exception:
        logger.exception("Error analizando %s; no se enviará una orden adicional", pair)


def _log_throttled(key, message, interval_seconds=60):
    now = time.monotonic()
    if now - _last_loop_error.get(key, 0) >= interval_seconds:
        logger.error(message)
        _last_loop_error[key] = now


def _ensure_mt5_connection():
    terminal = mt5.terminal_info()
    if terminal is not None and getattr(terminal, "connected", True):
        return trading_authorized() if TRADING_MODE in ("demo", "real") else True
    logger.warning("Conexión MT5 ausente; se intenta reconectar al terminal ya configurado")
    try:
        connect_mt5()
    except RuntimeError as exc:
        logger.error("Reconexión MT5 fallida: %s", exc)
        return False
    return trading_authorized() if TRADING_MODE in ("demo", "real") else True


async def position_supervision_loop():
    while True:
        try:
            if not _ensure_mt5_connection():
                monitor_demo_time_limit(unavailable="terminal_disconnected")
                await asyncio.sleep(POSITION_POLL_SECONDS)
                continue
            positions = mt5.positions_get()
            if positions is None:
                _log_throttled("positions", "No se pudo consultar la lista MT5; supervisión aplazada")
                monitor_demo_time_limit(unavailable="positions_query_unavailable")
                monitor_swap_reserve(None)
            else:
                tracked = {trade["position_ticket"] for trade in open_trades}
                orphaned = [
                    position for position in positions
                    if getattr(position, "magic", None) == BOT_MAGIC
                    and position.ticket not in tracked
                ]
                if orphaned:
                    logger.critical(
                        "Hay posiciones del bot sin estado local; se intenta recuperar antes de cualquier entrada"
                    )
                    restore_open_positions()
                if TRADING_MODE == "demo":
                    reconcile_demo_test_state()
                    positions = mt5.positions_get()
                    if positions is None:
                        _log_throttled("positions_after_reconcile", "No se pudo confirmar el snapshot tras reconciliar la prueba")
                        monitor_demo_time_limit(unavailable="positions_query_unavailable")
                        await asyncio.sleep(POSITION_POLL_SECONDS)
                        continue
                if ENABLE_DEMO_TIME_LIMIT:
                    monitor_demo_time_limit()
                    # A close response (including a timeout) may change the snapshot.
                    positions = mt5.positions_get()
                    if positions is None:
                        monitor_swap_reserve(None)
                        await asyncio.sleep(POSITION_POLL_SECONDS)
                        continue
                monitor_swap_reserve(positions)
                symbols = {trade["pair"] for trade in open_trades}
                ticks = {symbol: mt5.symbol_info_tick(symbol) for symbol in symbols}
                # El snapshot completo permite detectar cierres. Los gestores
                # de stop solo reciben posiciones atribuidas a la prueba temporal.
                check_trades(None, None, positions, ticks)
                managed_positions = positions
                if ENABLE_DEMO_TIME_LIMIT:
                    managed_positions = tuple(p for p in positions if verified_demo_managed_position(p))
                elif ENABLE_MULTI_DEMO:
                    managed_positions = tuple(p for p in positions if verified_multi_position(p))
                    multi_demo.reconcile_stops(managed_positions)
                moved_by_be = check_break_even(open_trades, managed_positions, ticks)
                check_trailing_stop(open_trades, managed_positions, ticks, skip_tickets=moved_by_be)
        except Exception:
            _log_throttled("supervision", "Error en supervisión de posiciones")
        await asyncio.sleep(POSITION_POLL_SECONDS)


def _trial_state_needs_reconciliation(state):
    return state.get("status") in {
        "submitting", "uncertain", "awaiting_order", "filled", "partial",
        "filled_protected", "filled_unprotected", "partial_protected",
        "partial_unprotected", "emergency_close_checking",
        "emergency_close_uncertain", "emergency_close_open",
        "emergency_close_failed", "emergency_close_check_rejected",
        "filled_closed_or_history_only", "unreadable",
    }


async def _wait_for_supervised_positions_to_close():
    logger.warning("Parada controlada: no habrá nuevas entradas; la supervisión seguirá activa hasta cerrar y registrar")
    while True:
        try:
            if not _ensure_mt5_connection():
                await asyncio.sleep(POSITION_POLL_SECONDS)
                continue
            positions = mt5.positions_get()
            orders = mt5.orders_get()
            if positions is None or orders is None:
                _log_throttled("shutdown_snapshot", "Parada aplazada: no se pudo confirmar el estado MT5")
                await asyncio.sleep(POSITION_POLL_SECONDS)
                continue
            bot_positions = [
                position for position in positions
                if getattr(position, "magic", None) == BOT_MAGIC
            ]
            bot_orders = [
                order for order in orders
                if getattr(order, "magic", None) == BOT_MAGIC
            ]
            state = reconcile_demo_test_state() if TRADING_MODE == "demo" else {}
            if (not bot_positions and not bot_orders and not open_trades
                    and not _trial_state_needs_reconciliation(state) and not demo_time_limit_pending()
                    and not (ENABLE_MULTI_DEMO and multi_demo.unresolved_attempt())):
                return
            await asyncio.sleep(POSITION_POLL_SECONDS)
        except asyncio.CancelledError:
            # A second Ctrl+C cannot silently cancel the active supervisor.
            logger.critical("Parada adicional ignorada mientras MT5 aún requiere reconciliación/supervisión")
        except Exception:
            logger.exception("Parada aplazada por error al reconciliar posiciones")
            await asyncio.sleep(POSITION_POLL_SECONDS)


async def run(*, entry_until_utc=None, stop_requested=None):
    if TRADING_MODE == "real" or ALLOW_REAL_TRADING:
        raise PermissionError("esta copia no autoriza trading real")
    if TRADING_MODE == "demo" and not ENABLE_MULTI_DEMO:
        raise PermissionError("esta copia requiere autorización independiente DEMO multiinstrumento")
    guard = multi_demo.run_guard() if TRADING_MODE == "demo" else nullcontext()
    with guard:
        await _run(entry_until_utc=entry_until_utc, stop_requested=stop_requested)


async def analyze_cycle(now):
    candle_expected = multi_demo.latest_closed_m15(now)
    for pair in multi_demo.analysis_symbols():
        await analyze_pair(pair, candle_expected=candle_expected)


async def _run(*, entry_until_utc=None, stop_requested=None):
    connect_mt5()
    supervisor = None
    try:
        recovery_ready = True
        if TRADING_MODE in ("demo", "real"):
            trading_authorized()
            recovery_ready = restore_open_positions()
            if TRADING_MODE == "demo":
                recovery_ready = verify_demo_startup_state() and recovery_ready
                trial_state = reconcile_demo_test_state()
                if _trial_state_needs_reconciliation(trial_state):
                    recovery_ready = False
                    logger.critical("Prueba DEMO bloqueada hasta reconciliar el intento previo: %s", trial_state.get("status"))
            if not recovery_ready:
                logger.critical("Recuperación incompleta; nuevas entradas bloqueadas hasta confirmar posiciones y estado")
            supervisor = asyncio.create_task(
                position_supervision_loop(), name="position-supervision"
            )
        elif TRADING_MODE != "signals":
            raise ValueError("TRADING_MODE debe ser signals, demo o real")

        while True:
            if stop_requested and stop_requested():
                break
            if ENABLE_DEMO_TIME_LIMIT and demo_test_entry_locked():
                break
            if entry_until_utc is not None and datetime.now(timezone.utc) >= entry_until_utc:
                logger.info("Ventana de entradas agotada sin consumir otro intento")
                break
            if TRADING_MODE in ("demo", "real") and not recovery_ready:
                await asyncio.sleep(POSITION_POLL_SECONDS)
                if not _ensure_mt5_connection():
                    continue
                trial_state_ready = True
                startup_state_ready = True
                if TRADING_MODE == "demo":
                    startup_state_ready = verify_demo_startup_state()
                    trial_state = reconcile_demo_test_state()
                    trial_state_ready = not _trial_state_needs_reconciliation(trial_state)
                recovery_ready = (
                    restore_open_positions()
                    and startup_state_ready
                    and trial_state_ready
                )
                continue
            if entry_until_utc is None:
                await wait_next_candle(stop_requested)
            else:
                remaining = (entry_until_utc - datetime.now(timezone.utc)).total_seconds()
                try:
                    await asyncio.wait_for(wait_next_candle(stop_requested), timeout=remaining)
                except asyncio.TimeoutError:
                    logger.info("Ventana de entradas agotada")
                    break
            if ((stop_requested and stop_requested())
                    or (entry_until_utc is not None and datetime.now(timezone.utc) >= entry_until_utc)):
                break
            await analyze_cycle(datetime.now(timezone.utc))
    finally:
        if supervisor is not None:
            await _wait_for_supervised_positions_to_close()
            supervisor.cancel()
            try:
                await supervisor
            except asyncio.CancelledError:
                pass
        mt5.shutdown()


if __name__ == "__main__":
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        logger.info("Bot detenido por el usuario")
    except Exception:
        logger.exception("Error crítico del bot")
