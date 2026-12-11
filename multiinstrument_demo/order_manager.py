"""Fail-closed MT5 market-order validation and execution.

The module never retries a submitted order. Uncertain requests are persisted
and lock the symbol until MT5 positions can be reconciled or the intent is
manually reviewed.
"""
import json
import logging
import math
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from pathlib import Path

import MetaTrader5 as mt5
import multi_demo

from config import (
    ACCOUNT_STATE_NAMESPACE,
    ALLOW_REAL_TRADING,
    BOT_MAGIC,
    CONSERVATIVE_RISK_ENTRY_SLIPPAGE_POINTS,
    CONSERVATIVE_RISK_EXECUTION_COSTS,
    CONSERVATIVE_RISK_STATE_FILE,
    CONSERVATIVE_RISK_STOP_SLIPPAGE_POINTS,
    DAILY_LOSS_LIMIT_PCT,
    DEMO_TEST_MAX_OPEN_POSITIONS,
    DEMO_TEST_STATE_FILE,
    DEMO_TIME_LIMIT_AUTHORIZED_NAMESPACE,
    DEMO_TIME_LIMIT_EVIDENCE,
    DEMO_TIME_LIMIT_NOW,
    DEMO_TIME_LIMIT_STATE_FILE,
    ENABLE_CONSERVATIVE_RISK,
    ENABLE_DEMO_TIME_LIMIT,
    ENABLE_MULTI_DEMO,
    EXPECTED_ACCOUNT_LOGIN,
    EXPECTED_SERVER,
    MAX_DEVIATION_POINTS,
    MAX_OPEN_POSITIONS,
    MAX_SPREAD,
    MAX_TOTAL_RISK_PCT,
    PENDING_ORDERS_FILE,
    POSITION_RISK_STATE_FILE,
    PREVIOUS_DEMO_ACCOUNT_LOGIN,
    RISK_PER_TRADE_PCT,
    RISK_STATE_FILE,
    TRADING_MODE,
    account_state_namespace,
)
from conservative_risk import (
    count_scheduled_rollovers,
    estimate_costs_per_lot,
    reconcile_order_fill,
    size_order_conservatively,
    swap_reserve_details,
)
from mt5_data import calibrate_live_tick_timestamp
from demo_time_limit import SYMBOL as TIME_LIMIT_SYMBOL, Authorization, TimeLimit, market_open, utc
from demo_sessions import dated_rollovers, session_kind


logger = logging.getLogger(__name__)
_pending_state_error_logged = False
_conservative_last_tick_msc = {}
CONSERVATIVE_QUOTE_MAX_AGE_SECONDS = 60
_time_limit_last_alert = None


@dataclass
class OrderOutcome:
    status: str
    result: object = None
    request: dict | None = None
    position: object = None
    volume: float | None = None
    initial_risk: float | None = None
    risk_amount: float | None = None
    message: str = ""
    emergency_result: object = None
    protection_confirmed: bool | None = None
    conservative_risk: dict | None = None


def trading_authorized(mode=None):
    mode = TRADING_MODE if mode is None else mode
    if mode == "signals":
        return False
    if ENABLE_MULTI_DEMO:
        if mode != "demo":
            raise PermissionError("el perfil multiinstrumento solo permite DEMO")
        multi_demo.identity(mt5)
    if mode not in ("demo", "real"):
        raise ValueError("TRADING_MODE debe ser signals, demo o real")
    if mode == "real" and not ALLOW_REAL_TRADING:
        raise PermissionError(
            "Trading real bloqueado: requiere ALLOW_REAL_TRADING=True y TRADING_MODE='real'."
        )
    if EXPECTED_ACCOUNT_LOGIN in (None, "") or not EXPECTED_SERVER:
        raise PermissionError(
            "Trading automático bloqueado: configura EXPECTED_ACCOUNT_LOGIN y EXPECTED_SERVER."
        )

    terminal = mt5.terminal_info()
    account = mt5.account_info()
    if terminal is None or account is None:
        raise RuntimeError(f"No se pudo validar la cuenta MT5: {mt5.last_error()}")
    if not getattr(terminal, "connected", True):
        raise RuntimeError("El terminal MT5 no está conectado.")
    expected_mode = (
        mt5.ACCOUNT_TRADE_MODE_DEMO
        if mode == "demo"
        else mt5.ACCOUNT_TRADE_MODE_REAL
    )
    if getattr(account, "trade_mode", None) != expected_mode:
        raise PermissionError(f"La cuenta MT5 activa no es de tipo {mode}.")
    try:
        expected_login = int(EXPECTED_ACCOUNT_LOGIN)
    except (TypeError, ValueError) as exc:
        raise ValueError("EXPECTED_ACCOUNT_LOGIN debe ser numérico") from exc
    if mode == "demo" and ACCOUNT_STATE_NAMESPACE != account_state_namespace(EXPECTED_SERVER, expected_login):
        raise PermissionError("El estado persistente DEMO no está aislado para la cuenta autorizada.")
    if getattr(account, "login", None) != expected_login:
        raise PermissionError("El login activo no coincide con EXPECTED_ACCOUNT_LOGIN.")
    if getattr(account, "server", None) != EXPECTED_SERVER:
        raise PermissionError("El servidor activo no coincide con EXPECTED_SERVER.")
    if not getattr(account, "trade_allowed", True):
        raise PermissionError("La cuenta no permite operar.")
    if not getattr(account, "trade_expert", True):
        raise PermissionError("La cuenta no permite trading automatizado.")
    if ENABLE_MULTI_DEMO and (
            getattr(terminal, "tradeapi_disabled", None) is not False
            or getattr(terminal, "trade_allowed", None) is not True
            or getattr(account, "trade_allowed", None) is not True
            or getattr(account, "trade_expert", None) is not True):
        raise PermissionError("el terminal o la cuenta no confirman permisos para la API Python")
    if not getattr(terminal, "trade_allowed", True):
        raise PermissionError("El terminal tiene deshabilitado el trading algorítmico.")
    return True


def _validate_conservative_quote_freshness(symbol, tick, account, terminal, now_utc=None):
    """Validate DEMO identity and a calibrated, advancing live quote.

    ``time_msc`` is kept as received from MT5. The effective UTC timestamp is
    derived by the shared mt5_data calibration and is never written back to
    the tick or used for historical data.
    """
    if now_utc is None:
        now_utc = datetime.now(timezone.utc)
    if terminal is None or account is None or not getattr(terminal, "connected", False):
        raise ValueError("no se pudo confirmar terminal/cuenta para validar el tick")
    if (
        not getattr(terminal, "trade_allowed", False)
        or not getattr(account, "trade_allowed", False)
        or not getattr(account, "trade_expert", False)
    ):
        raise ValueError("el terminal no autoriza trading algorítmico")
    if getattr(account, "trade_mode", None) != mt5.ACCOUNT_TRADE_MODE_DEMO:
        raise ValueError("la protección conservadora solo valida una cuenta DEMO")
    try:
        expected_login = int(EXPECTED_ACCOUNT_LOGIN)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("login DEMO autorizado no está configurado") from exc
    server = getattr(account, "server", None)
    if (
        getattr(account, "login", None) != expected_login
        or not EXPECTED_SERVER
        or server != EXPECTED_SERVER
    ):
        raise ValueError("la identidad DEMO no coincide con la cuenta autorizada")

    calibration = calibrate_live_tick_timestamp(tick, now_utc, symbol, server)
    if calibration is None:
        raise ValueError("no se pudo calibrar de forma segura el timestamp del tick")
    age_seconds = float(calibration["age_seconds"])
    if age_seconds < -5 or age_seconds > CONSERVATIVE_QUOTE_MAX_AGE_SECONDS:
        raise ValueError("la cotización conservadora está antigua o en el futuro")

    raw_time_msc = int(calibration["raw_time_msc"])
    previous_time_msc = _conservative_last_tick_msc.get(symbol)
    if previous_time_msc is not None and raw_time_msc <= previous_time_msc:
        raise ValueError("el timestamp del tick no avanzó desde la lectura anterior")
    _conservative_last_tick_msc[symbol] = raw_time_msc
    return calibration


def verify_demo_startup_state():
    """Fail closed unless MT5 can enumerate current positions and orders."""
    if TRADING_MODE != "demo":
        return True
    if conservative_risk_locked():
        logger.critical("Bloqueo persistente de riesgo conservador activo; entradas DEMO detenidas")
        return False
    positions = mt5.positions_get()
    orders = mt5.orders_get()
    if positions is None or orders is None:
        logger.critical("No se pudo verificar posiciones y órdenes existentes; entradas DEMO bloqueadas")
        return False
    if orders:
        logger.critical("Hay órdenes pendientes al iniciar; entradas DEMO bloqueadas hasta su reconciliación")
        return False
    if ENABLE_MULTI_DEMO and not multi_startup_ready(positions):
        return False
    return True


def multi_startup_ready(positions):
    try:
        return (not multi_demo.unresolved_attempt() and not get_pending_orders()
                and not multi_unreconciled_closes(positions)
                and all(verified_multi_position(position) for position in positions))
    except (OSError, RuntimeError, ValueError, sqlite3.Error):
        return False


def multi_unreconciled_closes(positions):
    saved = _load_json(POSITION_RISK_STATE_FILE, {})
    return bool(saved.keys() - {str(p.ticket) for p in positions})


def verified_multi_position(position):
    """Attribute management to persisted ownership and consistent broker deals."""
    if getattr(position, "magic", None) != BOT_MAGIC:
        return None
    try:
        multi_demo.identity(mt5)
        saved = _load_json(POSITION_RISK_STATE_FILE, {}).get(str(position.ticket), {})
        pending = get_pending_orders().get(position.symbol, {})
        sources = [saved]
        if pending.get("position_ticket") == position.ticket:
            sources.append(pending)
        for source in sources:
            ownership = source.get("conservative_risk", {}).get("multi_demo")
            if ownership:
                identifier, first = multi_demo.opening_identity(
                    mt5, position, ownership["order"], BOT_MAGIC, allow_exit=True,
                )
                if identifier == ownership["position_id"] and first.time_msc == ownership["raw_fill_msc"]:
                    return ownership
    except (AttributeError, KeyError, OSError, RuntimeError, TypeError, ValueError, OverflowError):
        logger.warning("%s: posición multiinstrumento sin atribución comprobable", position.symbol)
    return None


def _load_json(path, default):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as file:
        value = json.load(file)
    if not isinstance(value, type(default)):
        raise ValueError(f"Estado persistido inválido: {os.path.basename(path)}")
    return value


def _atomic_json_write(path, value):
    temporary = f"{path}.tmp"
    with open(temporary, "w", encoding="utf-8") as file:
        json.dump(value, file, indent=2, sort_keys=True)
        file.flush()
        os.fsync(file.fileno())
    os.replace(temporary, path)


def _conservative_risk_latch_path():
    return f"{CONSERVATIVE_RISK_STATE_FILE}.locked"


def conservative_risk_locked():
    """A lock survives restarts; malformed state and filesystem errors fail closed."""
    if _state_path_exists_fail_closed(_conservative_risk_latch_path()):
        return True
    if not _state_path_exists_fail_closed(CONSERVATIVE_RISK_STATE_FILE):
        return False
    try:
        state = _load_json(CONSERVATIVE_RISK_STATE_FILE, {})
        if not isinstance(state, dict):
            return True
        return bool(state.get("locked", True) or state.get("broker_send_started", False))
    except (OSError, ValueError, json.JSONDecodeError):
        logger.critical("Estado de riesgo conservador ilegible; entradas bloqueadas")
        return True


def conservative_risk_state():
    if not _state_path_exists_fail_closed(CONSERVATIVE_RISK_STATE_FILE):
        locked = conservative_risk_locked()
        return {"locked": locked, "status": "missing_locked_record" if locked else "clear"}
    try:
        state = _load_json(CONSERVATIVE_RISK_STATE_FILE, {})
        if not isinstance(state, dict):
            return {"locked": True, "status": "unreadable"}
        state["locked"] = conservative_risk_locked()
        return state
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        logger.critical("Estado de riesgo conservador ilegible; entradas bloqueadas: %s", exc)
        return {"locked": True, "status": "unreadable"}


def _lock_conservative_risk(reason, evidence=None):
    """Latch new entries off durably; this function never unlocks or trades."""
    latch_path = _conservative_risk_latch_path()
    try:
        fd = os.open(latch_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        fd = None
    except OSError:
        logger.critical("No se pudo persistir el bloqueo de riesgo conservador; no se enviará ninguna orden")
        return False
    if fd is not None:
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                file.write("conservative risk lock\n")
                file.flush()
                os.fsync(file.fileno())
        except OSError:
            logger.exception("No se pudo completar el latch persistente del riesgo conservador")
            return False
    try:
        state = {}
        if _state_path_exists_fail_closed(CONSERVATIVE_RISK_STATE_FILE):
            try:
                state = _load_json(CONSERVATIVE_RISK_STATE_FILE, {})
            except (OSError, ValueError, json.JSONDecodeError):
                state = {"previous_state_unreadable": True}
        if not isinstance(state, dict):
            state = {"previous_state_invalid": True}
        safe_evidence = _json_safe(evidence or {})
        if isinstance(safe_evidence, dict):
            state.update(safe_evidence)
        state.update({
            "version": 1,
            "locked": True,
            "status": "locked",
            "reason": str(reason),
            "locked_at_utc": datetime.now(timezone.utc).isoformat(),
            "evidence": safe_evidence,
        })
        _atomic_json_write(CONSERVATIVE_RISK_STATE_FILE, state)
    except (OSError, ValueError, TypeError):
        logger.exception("No se pudo escribir el detalle del bloqueo; el latch queda conservado")
    logger.critical("Riesgo conservador: bloqueo persistente activado (%s)", reason)
    return True


def _lock_if_conservative_enabled(reason, evidence=None):
    if ENABLE_CONSERVATIVE_RISK:
        return _lock_conservative_risk(reason, evidence)
    return False


def _write_conservative_risk_state(**updates):
    if conservative_risk_locked():
        return False
    state = {}
    if _state_path_exists_fail_closed(CONSERVATIVE_RISK_STATE_FILE):
        state = _load_json(CONSERVATIVE_RISK_STATE_FILE, {})
        if not isinstance(state, dict):
            raise ValueError("Estado de riesgo conservador inválido")
    state.update(_json_safe(updates))
    state.setdefault("version", 1)
    state.setdefault("locked", False)
    _atomic_json_write(CONSERVATIVE_RISK_STATE_FILE, state)
    return True


def _finalize_conservative_risk_state(**updates):
    """Clear the in-flight marker only after a definite broker reconciliation."""
    if _state_path_exists_fail_closed(_conservative_risk_latch_path()):
        return False
    try:
        state = _load_json(CONSERVATIVE_RISK_STATE_FILE, {})
    except (OSError, ValueError, json.JSONDecodeError):
        return False
    if not isinstance(state, dict) or state.get("locked"):
        return False
    state.update(_json_safe(updates))
    state["broker_send_started"] = False
    state["locked"] = False
    _atomic_json_write(CONSERVATIVE_RISK_STATE_FILE, state)
    return True


def reconcile_and_clear_conservative_risk_lock(*, operator_acknowledged=False, verified_order_ticket=None):
    """Explicit DEMO-only unlock after broker history and exposure reconcile.

    This is never called automatically at startup. A human must acknowledge
    review, and all live positions/orders plus the referenced terminal order
    history must be available and reconciled first.
    """
    if not operator_acknowledged or TRADING_MODE != "demo":
        return False
    try:
        trading_authorized("demo")
        state = conservative_risk_state()
        if not state.get("locked"):
            return True
        if state.get("status") == "unreadable":
            return False
        if state.get("status") == "missing_locked_record":
            return False
        symbol = state.get("symbol")
        positions = mt5.positions_get(symbol=symbol) if symbol else mt5.positions_get()
        orders = mt5.orders_get()
        if positions is None or orders is None:
            return False
        if any(
            getattr(position, "magic", None) == BOT_MAGIC
            and (not symbol or getattr(position, "symbol", None) == symbol)
            for position in positions
        ):
            return False
        if any(
            (not symbol or getattr(order, "symbol", None) == symbol)
            and (getattr(order, "magic", None) == BOT_MAGIC
                 or int(getattr(order, "ticket", 0) or 0) == int(state.get("order_ticket") or 0))
            for order in orders
        ):
            return False

        if state.get("broker_send_started"):
            order_ticket = int(state.get("order_ticket") or verified_order_ticket or 0)
            if order_ticket <= 0:
                return False
            history = mt5.history_orders_get(ticket=order_ticket)
            deals = mt5.history_deals_get(ticket=order_ticket)
            if history is None or deals is None:
                return False
            historical = [order for order in history if int(getattr(order, "ticket", 0) or 0) == order_ticket]
            if len(historical) != 1:
                return False
            order = historical[0]
            if (symbol and getattr(order, "symbol", None) != symbol) or (
                getattr(order, "magic", None) != BOT_MAGIC
            ):
                return False
            terminal_states = {
                getattr(mt5, "ORDER_STATE_FILLED", object()),
                getattr(mt5, "ORDER_STATE_CANCELED", object()),
                getattr(mt5, "ORDER_STATE_REJECTED", object()),
                getattr(mt5, "ORDER_STATE_EXPIRED", object()),
            }
            if getattr(order, "state", None) not in terminal_states:
                return False
            if getattr(order, "state", None) == getattr(mt5, "ORDER_STATE_FILLED", object()) and not deals:
                return False

        state.update({
            "locked": False,
            # La marca de envío incierto solo se limpia después de comprobar
            # arriba el historial terminal del ticket y la exposición actual.
            "broker_send_started": False,
            "status": "reconciled_and_unlocked",
            "reconciled_at_utc": datetime.now(timezone.utc).isoformat(),
            "operator_acknowledged": True,
        })
        if verified_order_ticket is not None:
            state["verified_order_ticket"] = int(verified_order_ticket)
        _atomic_json_write(CONSERVATIVE_RISK_STATE_FILE, state)
        try:
            os.remove(_conservative_risk_latch_path())
        except FileNotFoundError:
            pass
        return not conservative_risk_locked()
    except Exception:
        logger.exception("No fue posible reconciliar el bloqueo conservador; permanece activo")
        return False


def _demo_claim_path():
    return f"{DEMO_TEST_STATE_FILE}.claimed"


def _state_path_exists_fail_closed(path):
    try:
        os.stat(path)
        return True
    except FileNotFoundError:
        return False
    except OSError as exc:
        logger.critical("No se pudo comprobar el archivo de estado %s; se bloquearán entradas: %s", path, exc)
        return True


def get_demo_test_state():
    """Read the one-shot DEMO state; malformed or interrupted state stays locked."""
    state_exists = _state_path_exists_fail_closed(DEMO_TEST_STATE_FILE)
    claim_exists = _state_path_exists_fail_closed(_demo_claim_path())
    if not state_exists:
        if claim_exists:
            return {
                "status": "uncertain",
                "attempt_claimed": True,
                "error": "interrupción durante la escritura del estado DEMO",
            }
        return {}
    try:
        state = _load_json(DEMO_TEST_STATE_FILE, {})
        if not isinstance(state, dict):
            raise ValueError("El estado de prueba DEMO no es un objeto JSON")
        state["attempt_claimed"] = claim_exists
        return state
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        logger.critical("Estado de prueba DEMO ilegible; nuevas entradas bloqueadas: %s", exc)
        return {"status": "unreadable", "attempt_claimed": True, "error": str(exc)}


def demo_test_entry_locked():
    if ENABLE_MULTI_DEMO:
        return False
    return (
        _state_path_exists_fail_closed(DEMO_TEST_STATE_FILE)
        or _state_path_exists_fail_closed(_demo_claim_path())
    )


def _claim_demo_test_entry(symbol, direction, request, *, execution_costs=None):
    """Durably reserve the sole broker-reaching entry before order_send."""
    claim_path = _demo_claim_path()
    claim_fd = os.open(claim_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(claim_fd, "w", encoding="utf-8") as claim_file:
            claim_file.write("demo test entry claimed\n")
            claim_file.flush()
            os.fsync(claim_file.fileno())
        _atomic_json_write(DEMO_TEST_STATE_FILE, {
            "version": 1,
            "attempt": 1,
            "status": "submitting",
            "symbol": symbol,
            "direction": direction,
            "claimed_at_utc": datetime.now(timezone.utc).isoformat(),
            "request": _json_safe(request),
            "response": None,
            "position_ticket": None,
            "emergency_close_attempted": False,
            **({"time_limit_namespace": ACCOUNT_STATE_NAMESPACE,
                "time_limit_deal_clock": DEMO_TIME_LIMIT_EVIDENCE["deal_clock"],
                "time_limit_swap_terms": DEMO_TIME_LIMIT_EVIDENCE["swap"],
                "time_limit_costs": execution_costs} if ENABLE_DEMO_TIME_LIMIT else {}),
        })
    except Exception:
        # The claim file is intentionally retained: a crash or failed write
        # after reservation must fail closed rather than permit another send.
        raise


def _json_safe(value):
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def broker_response_snapshot(result):
    if result is None:
        return None
    fields = (
        "retcode", "deal", "order", "volume", "price", "bid", "ask",
        "comment", "request_id", "retcode_external",
    )
    return {
        field: _json_safe(getattr(result, field))
        for field in fields
        if hasattr(result, field)
    }


def update_demo_test_state(**updates):
    if ENABLE_MULTI_DEMO:
        return None
    """Atomically update a claimed test record without ever clearing its latch."""
    if not demo_test_entry_locked():
        return False
    state = get_demo_test_state()
    if state.get("status") == "unreadable":
        return False
    state.pop("attempt_claimed", None)
    state.update(_json_safe(updates))
    _atomic_json_write(DEMO_TEST_STATE_FILE, state)
    return True


def _safe_update_demo_test_state(**updates):
    try:
        return update_demo_test_state(**updates)
    except Exception:
        logger.exception("No se pudo persistir el estado de la prueba DEMO")
        return False


def record_demo_test_close(ticket, profit, reason, closed_at_utc):
    if ENABLE_MULTI_DEMO:
        return None
    state = get_demo_test_state()
    if not state or state.get("status") == "unreadable":
        return False
    try:
        recorded_ticket = int(state.get("position_ticket") or 0)
    except (TypeError, ValueError):
        return False
    if recorded_ticket != int(ticket):
        return False
    return update_demo_test_state(
        status="closed",
        closed_at_utc=closed_at_utc,
        final_profit=float(profit),
        close_reason=str(reason),
    )


def _position_matches_demo_test(position, state):
    if getattr(position, "magic", None) != BOT_MAGIC:
        return False
    if getattr(position, "symbol", None) != state.get("symbol"):
        return False
    direction = state.get("direction")
    expected_type = mt5.POSITION_TYPE_BUY if direction == "BUY" else mt5.POSITION_TYPE_SELL
    if getattr(position, "type", None) != expected_type:
        return False
    ticket = state.get("position_ticket")
    try:
        if ticket and int(ticket) in (
            int(getattr(position, "ticket", 0) or 0),
            int(getattr(position, "identifier", 0) or 0),
        ):
            return True
        claimed = datetime.fromisoformat(state["claimed_at_utc"])
        if claimed.tzinfo is None:
            claimed = claimed.replace(tzinfo=timezone.utc)
        opened_at = datetime.fromtimestamp(float(position.time), tz=timezone.utc)
        requested_volume = float(state["request"]["volume"])
        actual_volume = float(position.volume)
        return (
            opened_at.timestamp() >= claimed.timestamp() - 5
            and math.isfinite(requested_volume)
            and math.isfinite(actual_volume)
            and 0 < actual_volume <= requested_volume + 1e-9
        )
    except (KeyError, OSError, OverflowError, TypeError, ValueError):
        return False


def reconcile_demo_test_state():
    if ENABLE_MULTI_DEMO:
        return {}
    """Reconcile a claimed one-shot entry from live MT5 state; never unlock it."""
    state = get_demo_test_state()
    if ENABLE_DEMO_TIME_LIMIT:
        # The expiry supervisor owns this trial's reconciliation. The legacy
        # symbol/magic/time fallback cannot establish ownership of a timed fill.
        return state
    if not state or state.get("status") == "unreadable":
        return state
    if state.get("status") in {"rejected", "closed", "emergency_closed"}:
        return state

    if str(state.get("status", "")).startswith("emergency_close_"):
        ticket = int(state.get("position_ticket") or 0)
        if not ticket:
            return state
        current = mt5.positions_get(ticket=ticket)
        if current is None:
            update_demo_test_state(
                status="emergency_close_uncertain",
                reconciliation="position_query_unavailable",
                reconciled_at_utc=datetime.now(timezone.utc).isoformat(),
            )
        elif not any(int(getattr(p, "ticket", 0) or 0) == ticket for p in current):
            update_demo_test_state(
                status="emergency_closed",
                reconciliation="position_absence_confirmed",
                reconciled_at_utc=datetime.now(timezone.utc).isoformat(),
            )
        else:
            update_demo_test_state(
                status="emergency_close_open",
                reconciliation="position_still_open_no_retry",
                reconciled_at_utc=datetime.now(timezone.utc).isoformat(),
            )
            logger.critical(
                "ticket=%s: posición aún abierta tras el único cierre de emergencia; se requiere intervención manual",
                ticket,
            )
        return get_demo_test_state()

    positions = mt5.positions_get()
    orders = mt5.orders_get()
    if positions is None or orders is None:
        update_demo_test_state(
            reconciliation="incomplete",
            reconciled_at_utc=datetime.now(timezone.utc).isoformat(),
        )
        return get_demo_test_state()

    matching_positions = [p for p in positions if _position_matches_demo_test(p, state)]
    if len(matching_positions) == 1:
        position = matching_positions[0]
        if (
            (float(getattr(position, "sl", 0) or 0) <= 0 or float(getattr(position, "tp", 0) or 0) <= 0)
            and not state.get("emergency_close_attempted")
        ):
            request = state.get("request") or {}
            position = _ensure_position_protection(
                position,
                state.get("direction"),
                float(request.get("sl", 0) or 0),
                float(request.get("tp", 0) or 0),
            )
            if float(getattr(position, "sl", 0) or 0) <= 0 or float(getattr(position, "tp", 0) or 0) <= 0:
                _emergency_close_position(position)
                return get_demo_test_state()
        has_sl = float(getattr(position, "sl", 0) or 0) > 0
        has_tp = float(getattr(position, "tp", 0) or 0) > 0
        partial = (state.get("response") or {}).get("retcode") == getattr(
            mt5, "TRADE_RETCODE_DONE_PARTIAL", object()
        )
        status = (
            "partial_protected" if partial and has_sl and has_tp else
            "partial_unprotected" if partial else
            "filled_protected" if has_sl and has_tp else
            "filled_unprotected"
        )
        if (
            state.get("status") == status
            and state.get("position_ticket") == int(position.ticket)
            and float(state.get("current_sl", 0) or 0) == float(getattr(position, "sl", 0) or 0)
            and float(state.get("current_tp", 0) or 0) == float(getattr(position, "tp", 0) or 0)
        ):
            return state
        update_demo_test_state(
            status=status,
            position_ticket=int(position.ticket),
            current_sl=float(getattr(position, "sl", 0) or 0),
            current_tp=float(getattr(position, "tp", 0) or 0),
            reconciliation="position_confirmed",
            reconciled_at_utc=datetime.now(timezone.utc).isoformat(),
        )
        if not (has_sl and has_tp):
            logger.critical(
                "%s ticket=%s: posición reconciliada sin SL/TP confirmados; nuevas entradas bloqueadas",
                position.symbol, position.ticket,
            )
        return get_demo_test_state()

    if len(matching_positions) > 1:
        update_demo_test_state(
            status="uncertain",
            reconciliation="multiple_matching_positions",
            reconciled_at_utc=datetime.now(timezone.utc).isoformat(),
        )
        return get_demo_test_state()

    bot_orders = [
        order for order in orders
        if getattr(order, "magic", None) == BOT_MAGIC
        and getattr(order, "symbol", None) == state.get("symbol")
    ]
    if bot_orders:
        update_demo_test_state(
            status="awaiting_order",
            order_ticket=int(getattr(bot_orders[0], "ticket", 0) or 0),
            reconciliation="pending_order_confirmed",
            reconciled_at_utc=datetime.now(timezone.utc).isoformat(),
        )
        return get_demo_test_state()

    try:
        claimed = datetime.fromisoformat(state["claimed_at_utc"])
        if claimed.tzinfo is None:
            claimed = claimed.replace(tzinfo=timezone.utc)
    except (KeyError, TypeError, ValueError):
        claimed = datetime.now(timezone.utc)
    history = mt5.history_deals_get(claimed, datetime.now(timezone.utc))
    if history is None:
        update_demo_test_state(
            reconciliation="history_unavailable",
            reconciled_at_utc=datetime.now(timezone.utc).isoformat(),
        )
        return get_demo_test_state()
    expected_entry_type = (
        getattr(mt5, "DEAL_TYPE_BUY", object())
        if state.get("direction") == "BUY"
        else getattr(mt5, "DEAL_TYPE_SELL", object())
    )
    expected_exit_type = (
        getattr(mt5, "DEAL_TYPE_SELL", object())
        if state.get("direction") == "BUY"
        else getattr(mt5, "DEAL_TYPE_BUY", object())
    )
    matching_deals = []
    for deal in history:
        if (
            getattr(deal, "magic", None) != BOT_MAGIC
            or getattr(deal, "symbol", None) != state.get("symbol")
        ):
            continue
        try:
            deal_time = float(getattr(deal, "time", 0) or 0)
            if deal_time < claimed.timestamp() - 5:
                continue
        except (TypeError, ValueError):
            continue
        matching_deals.append(deal)
    if matching_deals:
        entry_value = getattr(mt5, "DEAL_ENTRY_IN", object())
        exit_values = {
            getattr(mt5, "DEAL_ENTRY_OUT", object()),
            getattr(mt5, "DEAL_ENTRY_OUT_BY", object()),
        }
        entries = [
            deal for deal in matching_deals
            if getattr(deal, "entry", None) == entry_value
            and getattr(deal, "type", None) == expected_entry_type
        ]
        exits = [
            deal for deal in matching_deals
            if getattr(deal, "entry", None) in exit_values
            and getattr(deal, "type", None) == expected_exit_type
        ]
        entry_deal = entries[0] if entries else matching_deals[0]
        if entries and exits and int(getattr(entry_deal, "position_id", 0) or 0):
            position_id = int(getattr(entry_deal, "position_id", 0) or 0)
            related_exits = [
                deal for deal in exits
                if int(getattr(deal, "position_id", 0) or 0) == position_id
            ]
            if related_exits:
                profit = sum(
                    float(getattr(deal, "profit", 0) or 0)
                    + float(getattr(deal, "commission", 0) or 0)
                    + float(getattr(deal, "swap", 0) or 0)
                    for deal in matching_deals
                    if int(getattr(deal, "position_id", 0) or 0) == position_id
                )
                closed_at = max(float(getattr(deal, "time", 0) or 0) for deal in related_exits)
                update_demo_test_state(
                    status="closed",
                    position_ticket=position_id,
                    deal_ticket=int(getattr(entry_deal, "ticket", 0) or 0),
                    final_profit=round(profit, 2),
                    close_reason="reconciled_from_mt5_history",
                    closed_at_utc=datetime.fromtimestamp(closed_at, tz=timezone.utc).isoformat(),
                    reconciliation="entry_and_exit_deals_confirmed",
                    reconciled_at_utc=datetime.now(timezone.utc).isoformat(),
                )
            else:
                update_demo_test_state(
                    status="filled",
                    position_ticket=position_id,
                    deal_ticket=int(getattr(entry_deal, "ticket", 0) or 0),
                    reconciliation="entry_deal_confirmed_exit_not_yet_visible",
                    reconciled_at_utc=datetime.now(timezone.utc).isoformat(),
                )
        else:
            update_demo_test_state(
                status="filled",
                position_ticket=int(getattr(entry_deal, "position_id", 0) or 0),
                deal_ticket=int(getattr(entry_deal, "ticket", 0) or 0),
                reconciliation="history_deal_confirmed",
                reconciled_at_utc=datetime.now(timezone.utc).isoformat(),
            )
        return get_demo_test_state()

    history_orders = mt5.history_orders_get(claimed, datetime.now(timezone.utc))
    if history_orders is None:
        update_demo_test_state(
            reconciliation="order_history_unavailable",
            reconciled_at_utc=datetime.now(timezone.utc).isoformat(),
        )
        return get_demo_test_state()
    expected_order_type = (
        mt5.ORDER_TYPE_BUY if state.get("direction") == "BUY" else mt5.ORDER_TYPE_SELL
    )
    matching_history_orders = []
    for order in history_orders:
        if (
            getattr(order, "magic", None) != BOT_MAGIC
            or getattr(order, "symbol", None) != state.get("symbol")
            or getattr(order, "type", None) != expected_order_type
        ):
            continue
        try:
            setup_time = float(getattr(order, "time_setup", 0) or 0)
            if setup_time >= claimed.timestamp() - 5:
                matching_history_orders.append(order)
        except (TypeError, ValueError):
            continue
    if matching_history_orders:
        historical_order = matching_history_orders[-1]
        order_state = getattr(historical_order, "state", None)
        rejected_states = {
            getattr(mt5, "ORDER_STATE_CANCELED", object()),
            getattr(mt5, "ORDER_STATE_REJECTED", object()),
            getattr(mt5, "ORDER_STATE_EXPIRED", object()),
        }
        if order_state in rejected_states:
            update_demo_test_state(
                status="rejected",
                order_ticket=int(getattr(historical_order, "ticket", 0) or 0),
                reconciliation="historical_order_rejection_confirmed",
                historical_order_state=int(order_state),
                reconciled=True,
                reconciled_at_utc=datetime.now(timezone.utc).isoformat(),
            )
        elif order_state == getattr(mt5, "ORDER_STATE_FILLED", object()):
            update_demo_test_state(
                status="filled",
                order_ticket=int(getattr(historical_order, "ticket", 0) or 0),
                reconciliation="historical_filled_order_confirmed",
                historical_order_state=int(order_state),
                reconciled_at_utc=datetime.now(timezone.utc).isoformat(),
            )
        else:
            update_demo_test_state(
                status="uncertain",
                order_ticket=int(getattr(historical_order, "ticket", 0) or 0),
                reconciliation="historical_order_state_not_final",
                historical_order_state=int(order_state) if order_state is not None else None,
                reconciled_at_utc=datetime.now(timezone.utc).isoformat(),
            )
        return get_demo_test_state()

    update_demo_test_state(
        status="uncertain",
        reconciliation="no_matching_position_order_or_deal",
        reconciled_at_utc=datetime.now(timezone.utc).isoformat(),
    )
    return get_demo_test_state()


def get_pending_orders():
    global _pending_state_error_logged
    try:
        return _load_json(PENDING_ORDERS_FILE, {})
    except (OSError, ValueError, json.JSONDecodeError):
        if not _pending_state_error_logged:
            logger.exception("No se pudo leer pending_orders.json; se bloquearán nuevas órdenes")
            _pending_state_error_logged = True
        return {"__STATE_ERROR__": {"status": "unreadable"}}


def has_pending_order(symbol):
    pending = get_pending_orders()
    return symbol in pending or "__STATE_ERROR__" in pending


def _save_pending(symbol, data=None):
    pending = get_pending_orders()
    if "__STATE_ERROR__" in pending:
        raise RuntimeError("Estado de órdenes inciertas ilegible; no se puede operar")
    if data is None:
        pending.pop(symbol, None)
    else:
        pending[symbol] = data
    _atomic_json_write(PENDING_ORDERS_FILE, pending)


def finalize_order(symbol, ticket=None):
    pending = get_pending_orders()
    record = pending.get(symbol)
    if record is None:
        return
    if ticket is not None and record.get("position_ticket") not in (None, ticket):
        raise RuntimeError("El ticket registrado no coincide con la orden pendiente")
    if ENABLE_MULTI_DEMO:
        if ticket is None or record.get("status") not in ("filled", "partial"):
            raise RuntimeError("no se puede finalizar una entrada sin confirmación")
        saved = _load_json(POSITION_RISK_STATE_FILE, {}).get(str(ticket), {})
        proven = saved.get("conservative_risk", {}).get("multi_demo")
        if not proven or proven != record.get("conservative_risk", {}).get("multi_demo"):
            raise RuntimeError("falta la propiedad persistente de la posición")
        multi_demo.settle_attempt(symbol, datetime.fromisoformat(record["candle_utc"]),
                                  direction=proven["direction"], fill=proven["fill_utc"])
    _save_pending(symbol)


def get_filling_mode(symbol, info=None):
    info = info or mt5.symbol_info(symbol)
    if info is None:
        raise ValueError(f"No se pudo obtener información de {symbol}")
    # SYMBOL_FILLING_FOK/IOC son flags 1/2; ORDER_FILLING_FOK/IOC son
    # enumeraciones 0/1, por eso no se deben comparar directamente.
    supported = int(getattr(info, "filling_mode", 0) or 0)
    if supported & 1:
        return mt5.ORDER_FILLING_FOK
    if supported & 2:
        return mt5.ORDER_FILLING_IOC
    if getattr(info, "trade_exemode", None) != mt5.SYMBOL_TRADE_EXECUTION_MARKET:
        return mt5.ORDER_FILLING_RETURN
    raise ValueError(f"{symbol} no anuncia un modo de llenado compatible")


def _round_to_tick(price, tick_size, digits, rounding):
    if not math.isfinite(price) or not math.isfinite(tick_size) or tick_size <= 0:
        raise ValueError("Precio o trade_tick_size inválido")
    quotient = Decimal(str(price)) / Decimal(str(tick_size))
    epsilon = Decimal("1e-9")
    if rounding == ROUND_FLOOR:
        quotient += epsilon
    else:
        quotient -= epsilon
    units = quotient.to_integral_value(rounding=rounding)
    return round(float(units * Decimal(str(tick_size))), int(digits))


def normalize_price(symbol, price, *, upward=False, info=None):
    info = info or mt5.symbol_info(symbol)
    if info is None:
        raise ValueError(f"No se pudo obtener información de {symbol}")
    tick_size = float(getattr(info, "trade_tick_size", 0) or 0)
    rounding = ROUND_CEILING if upward else ROUND_FLOOR
    return _round_to_tick(float(price), tick_size, info.digits, rounding)


def normalize_volume(volume, info):
    minimum = float(getattr(info, "volume_min", 0) or 0)
    maximum = float(getattr(info, "volume_max", 0) or 0)
    step = float(getattr(info, "volume_step", 0) or 0)
    if not all(math.isfinite(value) and value > 0 for value in (minimum, maximum, step)):
        raise ValueError("Restricciones de volumen inválidas para el símbolo")
    if maximum < minimum:
        raise ValueError("volume_max es menor que volume_min")
    # Nunca se redondea hacia arriba: el volumen final no debe exceder el
    # riesgo monetario calculado.
    capped = min(float(volume), maximum)
    steps = math.floor((capped - minimum) / step + 1e-10)
    normalized = minimum + max(0, steps) * step
    decimals = max(0, min(8, len(str(step).split(".")[-1].rstrip("0"))))
    normalized = round(normalized, decimals)
    if normalized < minimum - 1e-10 or normalized > maximum + 1e-10:
        raise ValueError("Volumen normalizado fuera de límites")
    return normalized


def calculate_volume(symbol, direction, entry, sl, equity, risk_percent=None, info=None):
    info = info or mt5.symbol_info(symbol)
    if info is None:
        raise ValueError(f"No se pudo obtener información de {symbol}")
    risk_percent = RISK_PER_TRADE_PCT if risk_percent is None else risk_percent
    if not math.isfinite(float(equity)) or equity <= 0:
        raise ValueError("Equity inválido")
    if not math.isfinite(float(risk_percent)) or risk_percent <= 0:
        raise ValueError("RISK_PER_TRADE_PCT debe ser positivo")
    order_type = mt5.ORDER_TYPE_BUY if direction == "BUY" else mt5.ORDER_TYPE_SELL
    loss = mt5.order_calc_profit(order_type, symbol, 1.0, entry, sl)
    if loss is None or not math.isfinite(float(loss)) or abs(float(loss)) <= 0:
        raise ValueError("MT5 no pudo calcular la pérdida por lote")
    risk_amount = float(equity) * float(risk_percent) / 100.0
    raw_volume = risk_amount / abs(float(loss))
    volume = normalize_volume(raw_volume, info)
    if volume < float(info.volume_min) or volume <= 0:
        raise ValueError("El riesgo permitido es menor que el riesgo del volumen mínimo")
    actual_loss = mt5.order_calc_profit(order_type, symbol, volume, entry, sl)
    if actual_loss is None or not math.isfinite(float(actual_loss)):
        raise ValueError("No se pudo validar el riesgo del volumen normalizado")
    if abs(float(actual_loss)) > risk_amount + max(0.01, risk_amount * 1e-6):
        raise ValueError("El volumen mínimo excede el riesgo monetario configurado")
    return volume, abs(float(actual_loss)), risk_amount


def validate_stops(symbol, direction, tick, sl, tp, info=None):
    info = info or mt5.symbol_info(symbol)
    if info is None or tick is None:
        raise ValueError("No hay información de símbolo o cotización")
    bid = float(getattr(tick, "bid", 0) or 0)
    ask = float(getattr(tick, "ask", 0) or 0)
    if not all(math.isfinite(value) and value > 0 for value in (bid, ask)) or ask < bid:
        raise ValueError("Cotización inválida")
    point = float(getattr(info, "point", 0) or 0)
    tick_size = float(getattr(info, "trade_tick_size", 0) or 0)
    if point <= 0 or tick_size <= 0:
        raise ValueError("point/trade_tick_size inválido")
    min_distance = max(
        float(getattr(info, "trade_stops_level", 0) or 0),
        float(getattr(info, "trade_freeze_level", 0) or 0),
    ) * point
    min_distance = max(min_distance, tick_size)

    if direction == "BUY":
        sl = normalize_price(symbol, sl, upward=False, info=info)
        tp = normalize_price(symbol, tp, upward=True, info=info)
        if not sl < bid or bid - sl + 1e-12 < min_distance:
            raise ValueError("BUY SL está del lado inválido o dentro del nivel mínimo")
        if not tp > ask or tp - bid + 1e-12 < min_distance:
            raise ValueError("BUY TP está del lado inválido o dentro del nivel mínimo")
    elif direction == "SELL":
        sl = normalize_price(symbol, sl, upward=True, info=info)
        tp = normalize_price(symbol, tp, upward=False, info=info)
        if not sl > ask or sl - ask + 1e-12 < min_distance:
            raise ValueError("SELL SL está del lado inválido o dentro del nivel mínimo")
        if not tp < bid or ask - tp + 1e-12 < min_distance:
            raise ValueError("SELL TP está del lado inválido o dentro del nivel mínimo")
    else:
        raise ValueError("La señal debe ser BUY o SELL")
    return sl, tp


def _daily_loss_allowed(account, positions):
    if DAILY_LOSS_LIMIT_PCT <= 0:
        return True, ""
    now = multi_demo.now_utc() if ENABLE_MULTI_DEMO else datetime.now(timezone.utc)
    today = now.date().isoformat()
    state = _load_json(RISK_STATE_FILE, {})
    if state.get("daily_loss_lock_date") == today:
        return False, "límite de pérdida diaria ya alcanzado"
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    try:
        deals = tuple(multi_demo.daily_trading_deals(mt5, start, now)) if ENABLE_MULTI_DEMO else mt5.history_deals_get(start, now)
    except (ValueError, AttributeError, TypeError, OverflowError, OSError):
        return False, "no se pudo verificar el P/L diario en el historial MT5"
    if deals is None:
        return False, "no se pudo verificar el P/L diario en el historial MT5"
    closed_pnl = sum(
        float(getattr(deal, "profit", 0.0) or 0.0)
        + float(getattr(deal, "commission", 0.0) or 0.0)
        + float(getattr(deal, "swap", 0.0) or 0.0)
        + (float(getattr(deal, "fee", 0.0) or 0.0) if ENABLE_MULTI_DEMO else 0.0)
        for deal in deals
    )
    floating_pnl = sum(float(getattr(position, "profit", 0.0) or 0.0) for position in positions)
    daily_pnl = closed_pnl + floating_pnl
    limit = float(account.equity) * DAILY_LOSS_LIMIT_PCT / 100.0
    if not math.isfinite(daily_pnl) or not math.isfinite(limit) or limit <= 0:
        return False, "no se pudo verificar el P/L diario o su presupuesto"
    if daily_pnl <= -limit:
        state["daily_loss_lock_date"] = today
        state["daily_loss_pnl"] = round(daily_pnl, 2)
        _atomic_json_write(RISK_STATE_FILE, state)
        return False, "límite de pérdida diaria alcanzado"
    return True, ""


def _portfolio_risk(positions):
    if ENABLE_CONSERVATIVE_RISK:
        return _portfolio_risk_conservative(positions)
    total_risk = 0.0
    trade_state = _load_json(POSITION_RISK_STATE_FILE, {})
    for position in positions:
        sl = float(getattr(position, "sl", 0) or 0)
        if sl <= 0:
            return None
        direction = (
            mt5.ORDER_TYPE_BUY
            if position.type == mt5.POSITION_TYPE_BUY
            else mt5.ORDER_TYPE_SELL
        )
        stored_initial_sl = sl
        if getattr(position, "magic", None) == BOT_MAGIC:
            saved = trade_state.get(str(position.ticket), {})
            stored_initial_sl = float(saved.get("sl_initial", 0) or 0)
            if stored_initial_sl <= 0 or float(saved.get("initial_risk", 0) or 0) <= 0:
                return None
        loss = mt5.order_calc_profit(
            direction,
            position.symbol,
            float(position.volume),
            float(position.price_open),
            stored_initial_sl,
        )
        if loss is None or not math.isfinite(float(loss)):
            return None
        total_risk += abs(float(loss))
    return total_risk


def _portfolio_risk_conservative(positions):
    """Account-currency portfolio risk; missing risk provenance blocks entries."""
    try:
        account = mt5.account_info()
        if account is None or not getattr(account, "currency", None):
            return None
        currency = str(account.currency).upper()
        trade_state = _load_json(POSITION_RISK_STATE_FILE, {})
        if not isinstance(trade_state, dict):
            return None
        total_risk = 0.0
        for position in positions:
            volume = float(getattr(position, "volume", 0) or 0)
            entry = float(getattr(position, "price_open", 0) or 0)
            if not all(math.isfinite(value) and value > 0 for value in (volume, entry)):
                return None
            if getattr(position, "magic", None) == BOT_MAGIC:
                saved = trade_state.get(str(position.ticket), {})
                conservative = saved.get("conservative_risk", {}) if isinstance(saved, dict) else {}
                post_fill = conservative.get("post_fill", {}) if isinstance(conservative, dict) else {}
                if ENABLE_MULTI_DEMO:
                    stop, target = float(position.sl), float(position.tp)
                    original = float(saved["sl_initial"])
                    if not all(math.isfinite(x) and x > 0 for x in (stop, target, original)):
                        return None
                    if position.type == mt5.POSITION_TYPE_BUY and stop < original - 1e-12:
                        return None
                    if position.type == mt5.POSITION_TYPE_SELL and stop > original + 1e-12:
                        return None
                risk = post_fill.get("risk_estimate_money")
                risk_currency = post_fill.get("account_currency")
                if post_fill.get("status") not in ("within_budget", "partial_within_budget"):
                    return None
                if not math.isfinite(float(risk)) or float(risk) <= 0 or str(risk_currency).upper() != currency:
                    return None
                total_risk += float(risk)
                continue

            symbol = str(getattr(position, "symbol", "") or "")
            info = mt5.symbol_info(symbol)
            costs = CONSERVATIVE_RISK_EXECUTION_COSTS.get(symbol)
            stop_slippage = CONSERVATIVE_RISK_STOP_SLIPPAGE_POINTS.get(symbol)
            sl = float(getattr(position, "sl", 0) or 0)
            if info is None or not isinstance(costs, dict) or stop_slippage is None or sl <= 0:
                return None
            direction = "BUY" if position.type == mt5.POSITION_TYPE_BUY else "SELL"
            try:
                costs_per_lot = estimate_costs_per_lot(costs, currency, direction)
            except (TypeError, ValueError, OverflowError):
                return None
            point = float(info.point)
            tick_size = float(info.trade_tick_size)
            digits = int(info.digits)
            if position.type not in (mt5.POSITION_TYPE_BUY, mt5.POSITION_TYPE_SELL):
                return None
            is_buy = position.type == mt5.POSITION_TYPE_BUY
            action = mt5.ORDER_TYPE_BUY if is_buy else mt5.ORDER_TYPE_SELL
            sign = Decimal("1") if is_buy else Decimal("-1")
            adverse_sl = _round_to_tick(
                float(Decimal(str(sl)) - sign * Decimal(str(float(stop_slippage))) * Decimal(str(point))),
                tick_size,
                digits,
                ROUND_CEILING if not is_buy else ROUND_FLOOR,
            )
            loss = mt5.order_calc_profit(action, symbol, volume, entry, adverse_sl)
            if loss is None or not math.isfinite(float(loss)) or float(loss) >= 0:
                return None
            total_risk += abs(float(loss)) + volume * costs_per_lot
        return total_risk
    except (AttributeError, KeyError, OSError, TypeError, ValueError, OverflowError, json.JSONDecodeError):
        logger.exception("No se pudo reconstruir el riesgo agregado conservador")
        return None


def _time_limit_controller():
    namespace = ACCOUNT_STATE_NAMESPACE
    expected_path = f"demo_time_limit.acct-{namespace}.sqlite3"
    try:
        login = int(EXPECTED_ACCOUNT_LOGIN)
        previous = int(PREVIOUS_DEMO_ACCOUNT_LOGIN) if PREVIOUS_DEMO_ACCOUNT_LOGIN else None
        scoped = (account_state_namespace(EXPECTED_SERVER, login) == namespace
                  and Path(DEMO_TIME_LIMIT_STATE_FILE).name == expected_path)
    except (TypeError, ValueError, OverflowError):
        login, previous, scoped = 0, None, False
    authority = Authorization(
        ENABLE_DEMO_TIME_LIMIT, TRADING_MODE, ALLOW_REAL_TRADING, ENABLE_CONSERVATIVE_RISK,
        login, previous, EXPECTED_SERVER, namespace if scoped else "",
        DEMO_TIME_LIMIT_AUTHORIZED_NAMESPACE, BOT_MAGIC,
    )
    controller = TimeLimit(mt5, authority, DEMO_TIME_LIMIT_STATE_FILE, DEMO_TIME_LIMIT_EVIDENCE,
                           calibrate_live_tick_timestamp, get_filling_mode, MAX_DEVIATION_POINTS,
                           load_trial=get_demo_test_state)
    if DEMO_TIME_LIMIT_NOW is not None:
        controller.now = DEMO_TIME_LIMIT_NOW
    return controller


def monitor_demo_time_limit(unavailable=None):
    global _time_limit_last_alert
    if not ENABLE_DEMO_TIME_LIMIT:
        return "disabled"
    try:
        controller = _time_limit_controller()
        status = controller.note_offline(unavailable) if unavailable else controller.monitor(get_demo_test_state())
        if status == "closed":
            closed = controller.read()
            state = get_demo_test_state()
            if (closed and state.get("attempt_claimed") is True and state.get("status") != "closed"
                    and state.get("time_limit_namespace") == closed["namespace"]
                    and state.get("order_ticket") == closed["order"]
                    and (state.get("position_ticket") or state.get("time_limit_position_candidate")) == closed["ticket"]):
                _safe_update_demo_test_state(status="closed", reconciled=True, position_ticket=closed["ticket"],
                                             confirmed_fill_utc=closed["fill_utc"],
                                             reconciliation="time_limit_history_confirmed")
    except (OSError, ValueError, sqlite3.Error, TypeError, KeyError, AttributeError, RuntimeError) as exc:
        status = f"time_limit_unavailable:{type(exc).__name__}"
    if status != _time_limit_last_alert and status not in ("idle", "disabled", "tracking", "no_fill", "closed"):
        logger.warning("Control de vencimiento DEMO: %s", status)
    _time_limit_last_alert = status
    return status


def demo_time_limit_pending():
    if not ENABLE_DEMO_TIME_LIMIT:
        return False
    try:
        state = _time_limit_controller().read()
        return bool(state and state["status"] != "closed")
    except (OSError, ValueError, sqlite3.Error, TypeError, KeyError):
        return True


def verified_demo_managed_position(position):
    if not ENABLE_DEMO_TIME_LIMIT:
        return None
    try:
        return _time_limit_controller().verified_managed_position(position)
    except (AttributeError, KeyError, OSError, RuntimeError, TypeError, ValueError, sqlite3.Error):
        return None


def monitor_swap_reserve(positions, now_utc=None):
    """Block new exposure and alert if a bot position exceeds its swap reserve.

    This function never closes or modifies a position. The position manager
    continues Break Even and Trailing after this persistent entry lock.
    """
    if TRADING_MODE != "demo" or not ENABLE_CONSERVATIVE_RISK:
        return True
    if ENABLE_MULTI_DEMO and positions == ():
        return True
    if positions is None:
        if not conservative_risk_locked():
            _lock_conservative_risk("swap_monitor_positions_query_failed", {
                "broker_send_started": False,
            })
        return False
    try:
        now_utc = now_utc or (multi_demo.now_utc() if ENABLE_MULTI_DEMO else datetime.now(timezone.utc))
    except (ValueError, TypeError, OSError, RuntimeError):
        now_utc = None
    if not isinstance(now_utc, datetime) or now_utc.tzinfo is None:
        if not conservative_risk_locked():
            _lock_conservative_risk("swap_monitor_clock_invalid", {"broker_send_started": False})
        return False
    try:
        account = mt5.account_info()
        if account is None or not str(getattr(account, "currency", "") or "").strip():
            raise ValueError("account_currency_unavailable")
        account_currency = str(account.currency).upper()
        for position in positions:
            if getattr(position, "magic", None) != BOT_MAGIC:
                continue
            direction = (
                "BUY" if getattr(position, "type", None) == mt5.POSITION_TYPE_BUY
                else "SELL" if getattr(position, "type", None) == mt5.POSITION_TYPE_SELL
                else None
            )
            symbol = str(getattr(position, "symbol", "") or "")
            costs = CONSERVATIVE_RISK_EXECUTION_COSTS.get(symbol)
            funded_until = None
            market = None
            if ENABLE_DEMO_TIME_LIMIT and symbol == TIME_LIMIT_SYMBOL:
                controller = _time_limit_controller()
                timed = controller.read()
                if (not timed or timed["ticket"] != position.ticket
                        or timed["position_id"] != getattr(position, "identifier", None)):
                    raise ValueError("swap_monitor_verified_fill_time_unavailable")
                opened = utc(timed["fill_utc"]).timestamp()
                trial_costs = get_demo_test_state().get("time_limit_costs")
                if isinstance(trial_costs, dict):
                    costs = trial_costs
                    if "swap_funded_until_utc" in costs:
                        funded_until = utc(costs["swap_funded_until_utc"])
                controller.check_swap_terms(mt5.symbol_info(symbol), now_utc.astimezone(timezone.utc),
                                            funded_until or utc(timed["expires_utc"]))
                market = controller.evidence["market"]
            elif ENABLE_MULTI_DEMO:
                ownership = verified_multi_position(position)
                if not ownership:
                    raise ValueError("swap_monitor_multi_position_unverified")
                opened = utc(ownership["fill_utc"]).timestamp()
                costs = dict(ownership["costs"], swap_dated_rollovers_utc=ownership["rollovers_utc"])
                funded_until = utc(ownership["funded_until_utc"])
                if now_utc < funded_until:
                    profile = multi_demo.config.MULTI_DEMO_SYMBOLS[symbol]
                    market = multi_demo.load_dated_calendar(
                        profile["calendar"], now_utc, server=EXPECTED_SERVER, symbol=symbol,
                    )
                    tick = mt5.symbol_info_tick(symbol)
                    clock = calibrate_live_tick_timestamp(tick, now_utc, symbol, EXPECTED_SERVER)
                    kind = session_kind(market, now_utc)
                    if kind == "open":
                        if not clock or not -1 <= clock["age_seconds"] <= 60:
                            raise ValueError("swap_monitor_quote_unverified")
                        multi_demo.check_swap(mt5, profile, symbol, mt5.symbol_info(symbol),
                                              tick, now_utc, funded_until, costs)
            else:
                opened = float(getattr(position, "time", 0) or 0)
            if direction is None or not isinstance(costs, dict):
                raise ValueError("directional_swap_configuration_unavailable")
            reserve = swap_reserve_details(costs, account_currency, direction)
            volume = float(getattr(position, "volume", 0) or 0)
            accrued_swap = getattr(position, "swap", None)
            if (not math.isfinite(opened) or opened <= 0 or not math.isfinite(volume) or volume <= 0
                    or accrued_swap is None or not math.isfinite(float(accrued_swap))):
                raise ValueError("position_swap_or_open_time_unavailable")
            now_utc = now_utc.astimezone(timezone.utc)
            opened_utc = datetime.fromtimestamp(opened, tz=timezone.utc)
            age_seconds = (now_utc - opened_utc).total_seconds()
            if age_seconds < 0:
                raise ValueError("position_open_time_in_future")
            reserve_total = reserve["reserve_per_lot"] * volume
            swap_spent = max(0.0, -float(accrued_swap))
            horizon_end = funded_until or opened_utc + timedelta(hours=reserve["horizon_hours"])
            schedule = {
                "timezone_name": reserve["rollover_timezone"],
                "rollover_hour": reserve["rollover_hour"],
                "rollover_minute": reserve["rollover_minute"],
                "weekdays": reserve["rollover_weekdays"],
                "triple_weekday": reserve["triple_rollover_weekday"],
            }
            crossed_end = min(now_utc, horizon_end)
            remaining_start = max(now_utc, opened_utc)
            if funded_until is not None:
                dated = costs["swap_dated_rollovers_utc"]
                horizon_rollovers = dated_rollovers(dated, opened_utc, horizon_end, include_start=True)
                crossed_rollovers = dated_rollovers(dated, opened_utc, crossed_end, include_start=True)
                remaining_rollovers = dated_rollovers(dated, remaining_start, horizon_end)
                if now_utc < horizon_end:
                    session_kind(market, horizon_end)
                    current_events = market["rollovers_utc"]
                    if remaining_rollovers != dated_rollovers(current_events, remaining_start, horizon_end):
                        raise ValueError("swap_dated_schedule_changed")
            else:
                horizon_rollovers = count_scheduled_rollovers(opened_utc, horizon_end, **schedule)
                crossed_rollovers = count_scheduled_rollovers(opened_utc, crossed_end, **schedule)
                remaining_rollovers = count_scheduled_rollovers(
                    remaining_start, horizon_end, **schedule
                ) if remaining_start < horizon_end else {"event_count": 0, "weighted_units": 0, "events": []}
            coverage_remaining = reserve["rollovers_covered"] - crossed_rollovers["event_count"]
            weighted_coverage_remaining = reserve["rollover_units_covered"] - crossed_rollovers["weighted_units"]
            projected_remaining_money = (
                reserve["worst_case_debit_per_rollover"]
                * remaining_rollovers["weighted_units"]
                * volume
            )
            available_reserve_money = max(0.0, reserve_total - swap_spent)

            reason = None
            if horizon_rollovers["event_count"] > reserve["rollovers_covered"]:
                reason = "swap_reserve_horizon_rollover_coverage_insufficient"
            elif horizon_rollovers["weighted_units"] > reserve["rollover_units_covered"]:
                reason = "swap_reserve_horizon_triple_coverage_insufficient"
            elif crossed_rollovers["event_count"] > reserve["rollovers_covered"]:
                reason = "swap_rollover_coverage_exceeded"
            elif remaining_rollovers["event_count"] > coverage_remaining:
                reason = "swap_reserve_remaining_horizon_uncovered"
            elif remaining_rollovers["weighted_units"] > weighted_coverage_remaining:
                reason = "swap_reserve_remaining_triple_horizon_uncovered"
            elif available_reserve_money + 1e-12 < projected_remaining_money:
                reason = "swap_reserve_remaining_cost_uncovered"
            elif now_utc >= horizon_end:
                reason = "swap_reserve_horizon_exceeded"
            elif swap_spent >= reserve_total:
                reason = "swap_reserve_exhausted"

            if reason:
                evidence = {
                    "symbol": symbol,
                    "direction": direction,
                    "position_ticket": int(getattr(position, "ticket", 0) or 0),
                    "position_age_seconds": age_seconds,
                    "swap_spent_money": swap_spent,
                    "swap_reserve_money": reserve_total,
                    "swap_rollovers_covered": reserve["rollovers_covered"],
                    "swap_rollovers_scheduled_for_horizon": horizon_rollovers["event_count"],
                    "swap_rollovers_crossed": crossed_rollovers["event_count"],
                    "swap_rollovers_remaining": remaining_rollovers["event_count"],
                    "swap_rollover_units_crossed": crossed_rollovers["weighted_units"],
                    "swap_rollover_units_remaining": remaining_rollovers["weighted_units"],
                    "swap_reserve_available_money": available_reserve_money,
                    "swap_projected_remaining_money": projected_remaining_money,
                    "swap_horizon_hours": reserve["horizon_hours"],
                    "swap_funded_until_utc": horizon_end.isoformat(),
                    "broker_send_started": False,
                }
                if not conservative_risk_locked():
                    _lock_conservative_risk(reason, evidence)
                    logger.critical(
                        "%s ticket=%s: protección de swap (%s); nuevas entradas bloqueadas, posición permanece bajo supervisión",
                        symbol, evidence["position_ticket"], reason,
                    )
                return False
        return True
    except (AttributeError, KeyError, OSError, TypeError, ValueError, OverflowError, sqlite3.Error) as exc:
        if not conservative_risk_locked():
            detail = str(exc)
            reason = detail if detail.startswith("swap_") else "swap_monitor_unavailable_or_invalid"
            _lock_conservative_risk(reason, {
                "broker_send_started": False,
                "error": detail,
            })
        return False


def _symbol_trade_allowed(info, direction):
    mode = getattr(info, "trade_mode", None)
    if mode == mt5.SYMBOL_TRADE_MODE_FULL:
        return True
    if mode == mt5.SYMBOL_TRADE_MODE_LONGONLY:
        return direction == "BUY"
    if mode == mt5.SYMBOL_TRADE_MODE_SHORTONLY:
        return direction == "SELL"
    return False


def _find_position(symbol, direction, result):
    positions = mt5.positions_get(symbol=symbol)
    if positions is None:
        return None, "MT5 no confirmó la posición después del envío"
    matching = [
        position for position in positions
        if getattr(position, "magic", None) == BOT_MAGIC
        and position.type == (
            mt5.POSITION_TYPE_BUY if direction == "BUY" else mt5.POSITION_TYPE_SELL
        )
    ]
    order = int(getattr(result, "order", 0) or 0)
    exact = [
        position for position in matching
        if position.ticket == order or getattr(position, "identifier", None) == order
    ] if order else []
    if len(exact) == 1:
        return exact[0], ""
    if len(matching) == 1:
        return matching[0], ""
    return None, "La respuesta no identifica de forma única la posición; orden bloqueada para evitar duplicados"


def _ensure_position_protection(position, direction, requested_sl, requested_tp):
    """Make one bounded attempt to attach a missing SL/TP after a confirmed fill."""
    if float(getattr(position, "sl", 0) or 0) > 0 and float(getattr(position, "tp", 0) or 0) > 0:
        return position
    try:
        info = mt5.symbol_info(position.symbol)
        tick = mt5.symbol_info_tick(position.symbol)
        if info is None or tick is None:
            return position
        sl = float(getattr(position, "sl", 0) or requested_sl)
        tp = float(getattr(position, "tp", 0) or requested_tp)
        sl, tp = validate_stops(position.symbol, direction, tick, sl, tp, info)
    except (TypeError, ValueError, OverflowError):
        logger.critical("%s ticket=%s: falta SL/TP y el precio actual ya no permite adjuntarlos", position.symbol, position.ticket)
        return position
    except Exception:
        logger.exception("%s ticket=%s: no se pudo leer el estado actual para reparar SL/TP", position.symbol, position.ticket)
        return position
    request = {
        "action": mt5.TRADE_ACTION_SLTP,
        "position": position.ticket,
        "symbol": position.symbol,
        "sl": sl,
        "tp": tp,
    }
    try:
        if TRADING_MODE == "demo" and demo_test_entry_locked():
            _safe_update_demo_test_state(
                protection_repair_attempted=True,
                protection_repair_request=_json_safe(request),
            )
        checked = mt5.order_check(request)
        if checked is None or getattr(checked, "retcode", None) != 0:
            if TRADING_MODE == "demo" and demo_test_entry_locked():
                _safe_update_demo_test_state(
                    protection_repair_check=broker_response_snapshot(checked),
                    protection_repair_status="rejected",
                )
            logger.critical("%s ticket=%s: MT5 rechazó la comprobación de SL/TP", position.symbol, position.ticket)
            return position
        result = mt5.order_send(request)
        if result is None or result.retcode != mt5.TRADE_RETCODE_DONE:
            if TRADING_MODE == "demo" and demo_test_entry_locked():
                _safe_update_demo_test_state(
                    protection_repair_response=broker_response_snapshot(result),
                    protection_repair_status="uncertain" if result is None else "rejected",
                )
            logger.critical("%s ticket=%s: no se confirmó la protección SL/TP", position.symbol, position.ticket)
            return position
        refreshed = mt5.positions_get(ticket=position.ticket)
        if refreshed and len(refreshed) == 1:
            if TRADING_MODE == "demo" and demo_test_entry_locked():
                _safe_update_demo_test_state(
                    protection_repair_response=broker_response_snapshot(result),
                    protection_repair_status="sent",
                )
            return refreshed[0]
    except Exception:
        logger.exception("%s ticket=%s: error intentando adjuntar SL/TP", position.symbol, position.ticket)
    return position


def _emergency_close_position(position):
    if ENABLE_DEMO_TIME_LIMIT and getattr(position, "symbol", None) == TIME_LIMIT_SYMBOL:
        try:
            with _time_limit_controller().emergency_guard():
                return _execute_emergency_close(position)
        except (OSError, ValueError, sqlite3.Error, TypeError, KeyError):
            return None, "estado de vencimiento impide un segundo cierre hasta reconciliar"
    return _execute_emergency_close(position)


def _execute_emergency_close(position):
    """Make one checked emergency-close attempt and reconcile its result."""
    ticket = int(getattr(position, "ticket", 0) or 0)
    state = get_demo_test_state()
    if state.get("emergency_close_attempted"):
        logger.critical(
            "%s ticket=%s: el cierre de emergencia ya se intentó; no se reenviará",
            getattr(position, "symbol", "?"), ticket,
        )
        return None, "el cierre de emergencia ya fue intentado"

    try:
        trading_authorized("demo")
        current = mt5.positions_get(ticket=ticket)
        if current is None:
            update_demo_test_state(
                status="emergency_close_uncertain",
                emergency_close_attempted=True,
                emergency_close_message="consulta de posición devolvió None",
            )
            return None, "no se pudo reconciliar la posición antes del cierre"
        current = [p for p in current if int(getattr(p, "ticket", 0) or 0) == ticket]
        if not current:
            update_demo_test_state(
                status="emergency_closed",
                position_ticket=ticket,
                emergency_close_attempted=True,
                emergency_close_message="la posición ya no aparece abierta en MT5",
            )
            return None, "la posición ya estaba cerrada"
        if len(current) != 1:
            raise RuntimeError("MT5 no identificó una posición única para el cierre")
        position = current[0]
        info = mt5.symbol_info(position.symbol)
        tick = mt5.symbol_info_tick(position.symbol)
        if info is None or tick is None:
            raise RuntimeError("sin información de símbolo o cotización para cerrar")
        is_buy = position.type == mt5.POSITION_TYPE_BUY
        order_type = mt5.ORDER_TYPE_SELL if is_buy else mt5.ORDER_TYPE_BUY
        price = float(tick.bid if is_buy else tick.ask)
        volume = float(position.volume)
        if not all(math.isfinite(value) and value > 0 for value in (price, volume)):
            raise ValueError("precio o volumen de cierre inválido")
        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "position": ticket,
            "symbol": position.symbol,
            "volume": volume,
            "type": order_type,
            "price": price,
            "deviation": (min(MAX_DEVIATION_POINTS, math.floor(entry_slippage_points))
                          if ENABLE_MULTI_DEMO else MAX_DEVIATION_POINTS),
            "magic": BOT_MAGIC,
            "comment": "ForexBot emergency close",
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": get_filling_mode(position.symbol, info),
        }
        update_demo_test_state(
            status="emergency_close_checking",
            position_ticket=ticket,
            emergency_close_attempted=True,
            emergency_close_request=_json_safe(request),
            emergency_close_started_at_utc=datetime.now(timezone.utc).isoformat(),
        )
        checked = mt5.order_check(request)
        if checked is None or getattr(checked, "retcode", None) != 0:
            snapshot = broker_response_snapshot(checked)
            update_demo_test_state(
                status="emergency_close_check_rejected",
                emergency_close_check=snapshot,
                emergency_close_message="order_check rechazó el cierre de emergencia",
            )
            logger.critical(
                "%s ticket=%s: order_check rechazó el cierre de emergencia (%s)",
                position.symbol, ticket, snapshot,
            )
            return checked, "order_check rechazó el cierre de emergencia"

        result = mt5.order_send(request)
        response = broker_response_snapshot(result)
        remaining = mt5.positions_get(ticket=ticket)
        if remaining is None:
            status = "emergency_close_uncertain"
            message = "MT5 no permitió reconciliar el cierre de emergencia"
        elif not any(int(getattr(p, "ticket", 0) or 0) == ticket for p in remaining):
            status = "emergency_closed"
            message = "MT5 confirmó que la posición ya no está abierta"
        else:
            status = "emergency_close_open"
            message = "la posición continúa abierta después del único intento de cierre"
        update_demo_test_state(
            status=status,
            position_ticket=ticket,
            emergency_close_response=response,
            emergency_close_message=message,
            emergency_close_reconciled_at_utc=datetime.now(timezone.utc).isoformat(),
        )
        if status != "emergency_closed":
            logger.critical("%s ticket=%s: %s; se requiere intervención manual", position.symbol, ticket, message)
        else:
            logger.error("%s ticket=%s: %s", position.symbol, ticket, message)
        return result, message
    except Exception as exc:
        update_demo_test_state(
            status="emergency_close_failed",
            position_ticket=ticket,
            emergency_close_attempted=True,
            emergency_close_message=str(exc),
        )
        logger.exception("ticket=%s: falló el cierre de emergencia; no se reenviará", ticket)
        return None, str(exc)


_DEFINITE_REJECTIONS = {
    getattr(mt5, name)
    for name in (
        "TRADE_RETCODE_REQUOTE", "TRADE_RETCODE_REJECT", "TRADE_RETCODE_CANCEL",
        "TRADE_RETCODE_INVALID", "TRADE_RETCODE_INVALID_VOLUME",
        "TRADE_RETCODE_INVALID_PRICE", "TRADE_RETCODE_INVALID_STOPS",
        "TRADE_RETCODE_TRADE_DISABLED", "TRADE_RETCODE_MARKET_CLOSED",
        "TRADE_RETCODE_NO_MONEY", "TRADE_RETCODE_PRICE_CHANGED",
        "TRADE_RETCODE_PRICE_OFF", "TRADE_RETCODE_INVALID_FILL",
        "TRADE_RETCODE_ONLY_REAL", "TRADE_RETCODE_LIMIT_VOLUME",
        "TRADE_RETCODE_LONG_ONLY", "TRADE_RETCODE_SHORT_ONLY",
        "TRADE_RETCODE_CLOSE_ONLY", "TRADE_RETCODE_HEDGE_PROHIBITED",
    ) if hasattr(mt5, name)
}


def _monetary_risk_budget(account, positions, symbol):
    """Existing conservative admission, separated from broker execution."""
    daily_ok, daily_message = _daily_loss_allowed(account, positions)
    if not daily_ok:
        if ENABLE_CONSERVATIVE_RISK and "no se pudo verificar" in daily_message.lower():
            _lock_conservative_risk("daily_loss_history_unavailable", {"symbol": symbol, "broker_send_started": False})
        raise PermissionError(daily_message)
    portfolio_risk = _portfolio_risk(positions)
    if portfolio_risk is None:
        _lock_if_conservative_enabled("portfolio_risk_unavailable", {"symbol": symbol, "broker_send_started": False})
        raise ValueError("Exposición abierta desconocida o sin SL; nuevas entradas bloqueadas")
    max_risk = float(account.equity) * MAX_TOTAL_RISK_PCT / 100.0
    if portfolio_risk >= max_risk:
        raise ValueError("Se alcanzó MAX_TOTAL_RISK_PCT")
    return min(float(account.equity) * RISK_PER_TRADE_PCT / 100.0, max_risk - portfolio_risk)


def send_order(symbol, signal, sl, tp, *, candle_utc=None):
    multi_profile = None
    if ENABLE_MULTI_DEMO:
        try:
            multi_demo.execution_gate(refresh=True)
            multi_profile = multi_demo.eligible_signal(symbol, candle_utc, multi_demo.now_utc())
        except (RuntimeError, OSError, ValueError, sqlite3.Error) as exc:
            return OrderOutcome("blocked", message=str(exc))
    if ENABLE_DEMO_TIME_LIMIT:
        if symbol != TIME_LIMIT_SYMBOL or not _time_limit_controller().auth.valid():
            return OrderOutcome("blocked", message="prueba temporal limitada a GBPUSD DEMO autorizado")
    if ENABLE_CONSERVATIVE_RISK and TRADING_MODE != "demo":
        return OrderOutcome(
            "blocked",
            message="el riesgo conservador solo puede usarse con TRADING_MODE='demo'",
        )
    if TRADING_MODE == "demo" and conservative_risk_locked():
        state = conservative_risk_state()
        return OrderOutcome(
            "blocked",
            message=f"bloqueo persistente de riesgo conservador activo (estado={state.get('status', 'locked')})",
        )
    if TRADING_MODE == "demo" and demo_test_entry_locked():
        state = get_demo_test_state()
        return OrderOutcome(
            "blocked",
            message=f"prueba DEMO de una sola entrada bloqueada (estado={state.get('status', 'claimado')})",
        )
    pending_state = get_pending_orders()
    if "__STATE_ERROR__" in pending_state:
        _lock_if_conservative_enabled("pending_order_state_unreadable", {"symbol": symbol, "broker_send_started": False})
        return OrderOutcome("blocked", message="el estado persistente de órdenes no se puede leer")
    if symbol in pending_state or (ENABLE_MULTI_DEMO and pending_state):
        return OrderOutcome("blocked", message="hay una orden previa incierta para este símbolo")
    conservative_decision = None
    conservative_risk_record = None
    try:
        if not trading_authorized():
            raise PermissionError("TRADING_MODE='signals' no autoriza enviar órdenes")
        if TRADING_MODE == "demo" and demo_test_entry_locked():
            raise PermissionError("la prueba DEMO ya tiene un intento de entrada reservado")
        direction = str(signal).upper()
        info = mt5.symbol_info(symbol)
        if info is None:
            _lock_if_conservative_enabled("symbol_info_unavailable", {"symbol": symbol, "broker_send_started": False})
            raise ValueError(f"No existe el símbolo {symbol}")
        if not getattr(info, "visible", True) and (ENABLE_MULTI_DEMO or not mt5.symbol_select(symbol, True)):
            raise ValueError(f"No se pudo seleccionar {symbol} en Market Watch")
        info = mt5.symbol_info(symbol)
        if info is None or not _symbol_trade_allowed(info, direction):
            if info is None:
                _lock_if_conservative_enabled("symbol_info_unavailable_after_selection", {"symbol": symbol, "broker_send_started": False})
            raise ValueError(f"El modo de trading del símbolo no permite {direction}")

        existing = mt5.positions_get(symbol=symbol)
        if existing is None:
            _lock_if_conservative_enabled("positions_query_failed_pre_send", {"symbol": symbol, "broker_send_started": False})
            raise RuntimeError("No se pudo consultar posiciones; orden cancelada por seguridad")
        if len(existing):
            raise ValueError("Ya existe una posición abierta en el símbolo")
        conservative_terminal = None
        conservative_account = None
        if ENABLE_CONSERVATIVE_RISK:
            try:
                conservative_terminal = mt5.terminal_info()
                conservative_account = mt5.account_info()
            except Exception as exc:
                _lock_conservative_risk("quote_identity_query_failed", {
                    "symbol": symbol, "broker_send_started": False,
                    "error": str(exc),
                })
                raise RuntimeError("No se pudo validar la identidad DEMO antes de leer la cotización") from exc
            if conservative_terminal is None or conservative_account is None:
                _lock_conservative_risk("quote_identity_query_failed", {
                    "symbol": symbol, "broker_send_started": False,
                })
                raise RuntimeError("No se pudo validar la identidad DEMO antes de leer la cotización")

        tick = mt5.symbol_info_tick(symbol)
        if tick is None:
            _lock_if_conservative_enabled("quote_query_failed_pre_send", {"symbol": symbol, "broker_send_started": False})
            raise ValueError("No hay cotización actual")
        bid, ask = float(tick.bid), float(tick.ask)
        spread = ask - bid
        max_spread = MAX_SPREAD.get(symbol)
        if ENABLE_MULTI_DEMO and (max_spread is None or not all(
                math.isfinite(value) and value > 0 for value in (bid, ask)) or spread < 0):
            raise ValueError("Bid/Ask o límite de spread no verificable")
        if max_spread is not None and (not math.isfinite(spread) or spread > max_spread):
            raise ValueError(f"Spread fuera del máximo configurado ({spread})")
        if ENABLE_CONSERVATIVE_RISK:
            _validate_conservative_quote_freshness(
                symbol,
                tick,
                conservative_account,
                conservative_terminal,
                **({"now_utc": multi_demo.now_utc()} if ENABLE_MULTI_DEMO else {}),
            )
        else:
            tick_time = int(getattr(tick, "time_msc", 0) or 0)
            if tick_time:
                age = datetime.now(timezone.utc).timestamp() - tick_time / 1000.0
                if age > 60 or age < -5:
                    raise ValueError("La cotización está desactualizada")

        entry = ask if direction == "BUY" else bid
        sl, tp = validate_stops(symbol, direction, tick, float(sl), float(tp), info)
        account = conservative_account if ENABLE_CONSERVATIVE_RISK else mt5.account_info()
        if account is None or not math.isfinite(float(getattr(account, "equity", 0) or 0)):
            _lock_if_conservative_enabled("account_query_failed_pre_send", {"symbol": symbol, "broker_send_started": False})
            raise RuntimeError("No se pudo leer equity de la cuenta")
        positions = mt5.positions_get()
        if positions is None:
            _lock_if_conservative_enabled("positions_query_failed_for_exposure", {"symbol": symbol, "broker_send_started": False})
            raise RuntimeError("No se pudo consultar exposición abierta")
        if len(positions) >= MAX_OPEN_POSITIONS:
            raise ValueError("Se alcanzó MAX_OPEN_POSITIONS")
        if ENABLE_DEMO_TIME_LIMIT and positions:
            raise ValueError("la prueba temporal requiere una cuenta sin exposición previa")
        if TRADING_MODE == "demo":
            demo_positions = [
                position for position in positions
                if getattr(position, "magic", None) == BOT_MAGIC
            ]
            if not ENABLE_MULTI_DEMO and len(demo_positions) >= DEMO_TEST_MAX_OPEN_POSITIONS:
                raise ValueError("Se alcanzó el máximo de posiciones de la prueba DEMO")
            existing_orders = mt5.orders_get()
            if existing_orders is None:
                _lock_if_conservative_enabled("orders_query_failed_pre_send", {"symbol": symbol, "broker_send_started": False})
                raise RuntimeError("No se pudo consultar órdenes existentes; prueba DEMO bloqueada")
            if existing_orders:
                raise ValueError("Hay órdenes pendientes existentes; prueba DEMO bloqueada")
        if ENABLE_MULTI_DEMO and any(not verified_multi_position(p) for p in positions):
            raise ValueError("hay exposición ajena o sin atribución verificable")
        if ENABLE_MULTI_DEMO and multi_unreconciled_closes(positions):
            raise ValueError("hay posiciones sin cierre conciliado en el registro")
        risk_budget = _monetary_risk_budget(account, positions, symbol)
        # Usa risk_budget como importe objetivo, sin elevar el riesgo por
        # redondeo del volumen al mínimo del bróker.
        if ENABLE_CONSERVATIVE_RISK:
            try:
                entry_slippage_points = CONSERVATIVE_RISK_ENTRY_SLIPPAGE_POINTS[symbol]
                stop_slippage_points = CONSERVATIVE_RISK_STOP_SLIPPAGE_POINTS[symbol]
                execution_costs = CONSERVATIVE_RISK_EXECUTION_COSTS[symbol]
            except (KeyError, TypeError) as exc:
                if ENABLE_MULTI_DEMO:
                    return OrderOutcome("blocked", message="costes o buffers propios del símbolo ausentes")
                evidence = {
                    "symbol": symbol,
                    "direction": direction,
                    "broker_send_started": False,
                    "configuration_error": str(exc),
                }
                _lock_conservative_risk("explicit_conservative_risk_configuration_missing", evidence)
                return OrderOutcome("blocked", message="falta configuración explícita de riesgo conservador")
            if ENABLE_DEMO_TIME_LIMIT:
                try:
                    execution_costs = _time_limit_controller().validate_entry(symbol, info, tick, execution_costs)
                except (OSError, ValueError, sqlite3.Error, TypeError, KeyError, AttributeError, RuntimeError) as exc:
                    return OrderOutcome("blocked", message=f"cobertura temporal no verificada: {exc}")
            if ENABLE_MULTI_DEMO:
                now = multi_demo.now_utc()
                multi_plan = multi_demo.market_plan(mt5, multi_profile, symbol, info, tick, now, execution_costs)
                # Unknown fee/commission data is local to this symbol.
                estimate_costs_per_lot(execution_costs, account.currency, direction)
            volume_remaining = None
            volume_cap = None
            if float(getattr(info, "volume_limit", 0) or 0) > 0:
                # The DEMO path has already required no position in this
                # symbol and no pending orders before sizing.
                volume_remaining = float(info.volume_limit)
            if ENABLE_DEMO_TIME_LIMIT and DEMO_TIME_LIMIT_EVIDENCE.get("pilot_volume") == 0.01:
                if info.volume_min != 0.01 or info.volume_step != 0.01:
                    return OrderOutcome("blocked", message="lote mínimo o paso distinto de 0,01 en la prueba")
                volume_cap = 0.01
            try:
                conservative_decision = size_order_conservatively(
                    mt5,
                    symbol=symbol,
                    direction=direction,
                    bid=bid,
                    ask=ask,
                    stop_loss=sl,
                    equity=float(account.equity),
                    aggregate_risk_remaining_money=risk_budget,
                    margin_free_money=float(getattr(account, "margin_free", 0) or 0),
                    risk_percent=RISK_PER_TRADE_PCT,
                    entry_slippage_points=entry_slippage_points,
                    stop_slippage_points=stop_slippage_points,
                    costs=execution_costs,
                    symbol_volume_remaining=volume_remaining,
                    volume_cap=volume_cap,
                )
            except Exception as exc:
                _lock_conservative_risk("conservative_sizing_unexpected_error", {
                    "symbol": symbol, "direction": direction, "broker_send_started": False,
                    "error": str(exc),
                })
                return OrderOutcome("blocked", message="falló el sizing conservador; nuevas entradas bloqueadas")
            conservative_risk_record = conservative_decision.record()
            if not conservative_decision.accepted:
                reason = conservative_decision.reason or "conservative_risk_rejected"
                if reason.startswith((
                    "mt5_", "order_calc_", "account_", "symbol_specification",
                    "symbol_volume_limit", "symbol_volume_remaining", "symbol_tick_value",
                    "explicit_", "cost_currency", "invalid_or_unavailable_risk_input",
                )):
                    _lock_conservative_risk(reason, {
                        "symbol": symbol,
                        "direction": direction,
                        "broker_send_started": False,
                        "sizing": conservative_risk_record,
                    })
                logger.warning("%s: cálculo conservador rechazó la entrada: %s", symbol, reason)
                return OrderOutcome("rejected", message=f"riesgo conservador: {reason}", conservative_risk=conservative_risk_record)
            volume = float(conservative_decision.volume)
            if volume_cap is not None and (volume != volume_cap
                    or conservative_decision.adverse_risk_money > risk_budget + 1e-9):
                return OrderOutcome("rejected", message="0,01 lote excede el presupuesto conservador",
                                    conservative_risk=conservative_risk_record)
            risk_amount = float(conservative_decision.risk_budget_money)
            if not _write_conservative_risk_state(
                status="sizing_approved",
                locked=False,
                broker_send_started=False,
                symbol=symbol,
                direction=direction,
                sizing=conservative_risk_record,
            ):
                return OrderOutcome("blocked", message="bloqueo persistente de riesgo conservador activo")
        else:
            volume, risk_amount, _ = calculate_volume(
                symbol, direction, entry, sl, float(account.equity),
                risk_percent=risk_budget / float(account.equity) * 100.0,
                info=info,
            )
        order_type = mt5.ORDER_TYPE_BUY if direction == "BUY" else mt5.ORDER_TYPE_SELL
        if not ENABLE_CONSERVATIVE_RISK:
            margin = mt5.order_calc_margin(order_type, symbol, volume, entry)
            if margin is None or not math.isfinite(float(margin)):
                raise ValueError("MT5 no pudo calcular el margen requerido")
            if float(margin) > float(getattr(account, "margin_free", 0) or 0):
                raise ValueError("Margen libre insuficiente")

        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": symbol,
            "volume": volume,
            "type": order_type,
            "price": entry,
            "sl": sl,
            "tp": tp,
            "deviation": MAX_DEVIATION_POINTS,
            "magic": BOT_MAGIC,
            "comment": "ForexBot",
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": get_filling_mode(symbol, info),
        }
        if (ENABLE_DEMO_TIME_LIMIT or ENABLE_MULTI_DEMO) and request["type_filling"] not in (mt5.ORDER_FILLING_FOK, mt5.ORDER_FILLING_IOC):
            raise ValueError("la prueba temporal requiere una orden de entrada sin remanente pendiente")
        checked = mt5.order_check(request)
        if checked is None or getattr(checked, "retcode", None) != 0:
            retcode = getattr(checked, "retcode", None)
            comment = getattr(checked, "comment", "")
            raise ValueError(f"MT5 order_check rechazó la solicitud ({retcode}: {comment})")
        if ENABLE_DEMO_TIME_LIMIT:
            _time_limit_controller().account()

        intent = {
            "direction": direction,
            "sl": sl,
            "tp": tp,
            "requested_volume": volume,
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "status": "submitted",
        }
        if conservative_risk_record is not None:
            intent["conservative_risk"] = conservative_risk_record
        if ENABLE_MULTI_DEMO:
            trading_authorized()
            latest_account = mt5.account_info()
            latest_tick = mt5.symbol_info_tick(symbol)
            now = multi_demo.now_utc()
            calibration = calibrate_live_tick_timestamp(latest_tick, now, symbol, EXPECTED_SERVER)
            latest_positions = mt5.positions_get()
            if (latest_account is None or latest_account.login != account.login
                    or latest_account.equity < account.equity or latest_account.margin_free < account.margin_free
                    or not all(math.isfinite(value) for value in (latest_account.equity, latest_account.margin_free))
                    or latest_positions is None or mt5.orders_get() != ()
                    or multi_demo.exposure_snapshot(latest_positions) != multi_demo.exposure_snapshot(positions)
                    or not calibration or not -1 <= calibration["age_seconds"] <= 5
                    or (latest_tick.bid, latest_tick.ask) != (bid, ask)):
                raise PermissionError("cambió la cuenta, la exposición o la cotización antes del envío")
            if not _daily_loss_allowed(latest_account, latest_positions)[0]:
                raise PermissionError("límite diario no verificable antes del envío")
            multi_demo.eligible_signal(symbol, candle_utc, now)
            multi_demo.market_plan(mt5, multi_profile, symbol, mt5.symbol_info(symbol),
                                   latest_tick, now, execution_costs)
            intent["candle_utc"] = candle_utc.isoformat()
            multi_demo.reserve_attempt(symbol, candle_utc)
        elif TRADING_MODE == "demo":
            _claim_demo_test_entry(symbol, direction, request,
                                   execution_costs=execution_costs if ENABLE_DEMO_TIME_LIMIT else None)
        _save_pending(symbol, intent)
    except (ValueError, PermissionError, RuntimeError, OSError, json.JSONDecodeError, sqlite3.Error) as exc:
        logger.warning("%s: orden bloqueada antes del envío: %s", symbol, exc)
        if ENABLE_CONSERVATIVE_RISK and (
            (isinstance(exc, OSError) and not isinstance(exc, PermissionError))
            or isinstance(exc, json.JSONDecodeError)
        ):
            _lock_conservative_risk("pre_send_persistence_failure", {
                "symbol": symbol, "direction": locals().get("direction"),
                "broker_send_started": False, "error": str(exc),
                "sizing": conservative_risk_record,
            })
        return OrderOutcome("rejected", message=str(exc))

    if ENABLE_CONSERVATIVE_RISK:
        try:
            state_saved = _write_conservative_risk_state(
                status="broker_send_started",
                locked=False,
                broker_send_started=True,
                symbol=symbol,
                direction=direction,
                request=_json_safe(request),
                sizing=conservative_risk_record,
                broker_send_started_at_utc=datetime.now(timezone.utc).isoformat(),
            )
        except Exception:
            state_saved = False
            logger.exception("No se pudo persistir la reserva previa al envío conservador")
        if not state_saved:
            _lock_conservative_risk("pre_send_intent_not_persisted", {
                "symbol": symbol, "direction": direction,
                "broker_send_started": False, "sizing": conservative_risk_record,
                "request": _json_safe(request),
            })
            return OrderOutcome("blocked", message="no se pudo persistir la intención conservadora antes del envío")

    if ENABLE_DEMO_TIME_LIMIT:
        try:
            if mt5.positions_get() != () or mt5.orders_get() != ():
                raise ValueError("final_exposure_snapshot_not_empty_or_unavailable")
            controller = _time_limit_controller()
            controller.account()
            if DEMO_TIME_LIMIT_EVIDENCE.get("pilot_volume") == 0.01:
                now = controller.now()
                if not market_open(DEMO_TIME_LIMIT_EVIDENCE["market"], now):
                    raise ValueError("entry_market_closed_before_send")
                clock = controller.calibrate(tick, now, symbol, EXPECTED_SERVER)
                if not clock or not -1 <= clock["age_seconds"] <= 5:
                    raise ValueError("final_quote_or_utc_unverified")
        except Exception as exc:
            _safe_update_demo_test_state(status="pre_send_safety_unverified", reconciled=False)
            _lock_conservative_risk("time_limit_safety_unverified_before_send", {
                "symbol": symbol, "broker_send_started": False, "reason": str(exc),
            })
            return OrderOutcome("blocked", message="identidad o exposición DEMO sin verificar junto al envío")
    if ENABLE_MULTI_DEMO:
        try:
            multi_demo.execution_gate()
        except (OSError, RuntimeError, ValueError) as exc:
            try:
                if not _finalize_conservative_risk_state(status="pre_send_gate_blocked", broker_send_started=False):
                    raise ValueError("no se pudo confirmar que el envío fue omitido")
                multi_demo.settle_attempt(symbol, candle_utc)
                _save_pending(symbol)
            except (OSError, RuntimeError, ValueError, sqlite3.Error):
                _lock_conservative_risk("multi_execution_gate_cleanup_failed",
                                        {"symbol": symbol, "reason": str(exc), "broker_send_started": False})
            return OrderOutcome("blocked", message=str(exc))
    try:
        result = mt5.order_send(request)
    except Exception as exc:  # A transport exception after submission is ambiguous.
        logger.exception("%s: resultado de orden incierto; no se reenviará", symbol)
        if TRADING_MODE == "demo":
            _safe_update_demo_test_state(
                status="uncertain",
                response=None,
                send_error=str(exc),
                reconciled=False,
            )
        if ENABLE_CONSERVATIVE_RISK:
            _lock_conservative_risk("order_send_transport_exception", {
                "symbol": symbol, "direction": direction, "broker_send_started": True,
                "sizing": conservative_risk_record, "request": _json_safe(request),
            })
        return OrderOutcome("uncertain", request=request, volume=volume, risk_amount=risk_amount, message=str(exc), conservative_risk=conservative_risk_record)

    if result is None:
        message = f"order_send devolvió None: {mt5.last_error()}"
        if TRADING_MODE == "demo":
            _safe_update_demo_test_state(
                status="uncertain",
                response=None,
                send_error=message,
                reconciled=False,
            )
        if ENABLE_CONSERVATIVE_RISK:
            _lock_conservative_risk("order_send_response_none", {
                "symbol": symbol, "direction": direction, "broker_send_started": True,
                "sizing": conservative_risk_record, "request": _json_safe(request),
            })
        return OrderOutcome(
            "uncertain", request=request, volume=volume, risk_amount=risk_amount,
            message=message, conservative_risk=conservative_risk_record,
        )
    retcode = getattr(result, "retcode", None)
    result_snapshot = broker_response_snapshot(result)
    if retcode in _DEFINITE_REJECTIONS:
        if ENABLE_CONSERVATIVE_RISK:
            try:
                if not _finalize_conservative_risk_state(
                    status="rejected_reconciled",
                    retcode=retcode,
                    broker_send_started=False,
                    response=result_snapshot,
                    reconciled_at_utc=datetime.now(timezone.utc).isoformat(),
                ):
                    _lock_conservative_risk("definite_rejection_state_not_finalized", {
                        "symbol": symbol, "direction": direction, "broker_send_started": True,
                        "retcode": retcode, "response": result_snapshot,
                    })
            except Exception:
                _lock_conservative_risk("definite_rejection_state_write_failed", {
                    "symbol": symbol, "direction": direction, "broker_send_started": True,
                    "retcode": retcode, "response": result_snapshot,
                })
        try:
            if ENABLE_MULTI_DEMO and not conservative_risk_locked():
                multi_demo.settle_attempt(symbol, candle_utc)
            _save_pending(symbol)
        except Exception as exc:
            if ENABLE_CONSERVATIVE_RISK:
                _lock_conservative_risk("rejected_order_pending_state_write_failed", {
                    "symbol": symbol, "direction": direction, "broker_send_started": True,
                    "order_ticket": int(getattr(result, "order", 0) or 0),
                    "response": result_snapshot, "error": str(exc),
                })
            return OrderOutcome("uncertain", result=result, request=request, volume=volume,
                                risk_amount=risk_amount, message="rechazo recibido pero no se pudo persistir la reconciliación",
                                conservative_risk=conservative_risk_record)
        if TRADING_MODE == "demo":
            _safe_update_demo_test_state(
                status="rejected",
                response=result_snapshot,
                reconciled=True,
                reconciled_at_utc=datetime.now(timezone.utc).isoformat(),
            )
        return OrderOutcome("rejected", result=result, request=request, volume=volume, risk_amount=risk_amount, message=f"retcode={retcode}", conservative_risk=conservative_risk_record)
    if retcode not in (mt5.TRADE_RETCODE_DONE, mt5.TRADE_RETCODE_DONE_PARTIAL):
        try:
            pending = get_pending_orders().get(symbol, {})
            pending.update({
                "status": "uncertain",
                "retcode": retcode,
                "order": int(getattr(result, "order", 0) or 0),
                "deal": int(getattr(result, "deal", 0) or 0),
            })
            _save_pending(symbol, pending)
        except (OSError, RuntimeError, ValueError):
            logger.exception("No se pudo persistir el estado incierto de %s", symbol)
        if TRADING_MODE == "demo":
            _safe_update_demo_test_state(
                status="uncertain",
                response=result_snapshot,
                reconciled=False,
            )
        if ENABLE_CONSERVATIVE_RISK:
            _lock_conservative_risk("order_send_nonterminal_or_ambiguous_retcode", {
                "symbol": symbol, "direction": direction, "broker_send_started": True,
                "retcode": retcode, "order_ticket": int(getattr(result, "order", 0) or 0),
                "deal_ticket": int(getattr(result, "deal", 0) or 0),
                "sizing": conservative_risk_record, "response": result_snapshot,
            })
        return OrderOutcome("uncertain", result=result, request=request, volume=volume, risk_amount=risk_amount, message=f"retcode={retcode}; no se reenviará", conservative_risk=conservative_risk_record)

    pending = get_pending_orders().get(symbol, {})
    pending.update({
        "status": "filled" if retcode == mt5.TRADE_RETCODE_DONE else "partial",
        "order": int(getattr(result, "order", 0) or 0),
        "deal": int(getattr(result, "deal", 0) or 0),
        "retcode": retcode,
    })
    try:
        _save_pending(symbol, pending)
    except Exception as exc:
        if ENABLE_CONSERVATIVE_RISK:
            _lock_conservative_risk("post_fill_pending_state_write_failed", {
                "symbol": symbol, "direction": direction, "broker_send_started": True,
                "order_ticket": int(getattr(result, "order", 0) or 0),
                "deal_ticket": int(getattr(result, "deal", 0) or 0),
                "response": result_snapshot, "error": str(exc),
            })
        return OrderOutcome("uncertain", result=result, request=request, volume=volume,
                            risk_amount=risk_amount, message="fill recibido pero no se pudo persistir; nuevas entradas bloqueadas",
                            conservative_risk=conservative_risk_record)
    if TRADING_MODE == "demo":
        _safe_update_demo_test_state(
            status="partial" if retcode == mt5.TRADE_RETCODE_DONE_PARTIAL else "filled",
            response=result_snapshot,
            order_ticket=int(getattr(result, "order", 0) or 0),
            deal_ticket=int(getattr(result, "deal", 0) or 0),
            reconciled=False,
        )
    position, message = _find_position(symbol, direction, result)
    if position is None:
        if ENABLE_CONSERVATIVE_RISK:
            _lock_conservative_risk("filled_position_not_reconciled", {
                "symbol": symbol, "direction": direction, "broker_send_started": True,
                "order_ticket": int(getattr(result, "order", 0) or 0),
                "deal_ticket": int(getattr(result, "deal", 0) or 0),
                "response": result_snapshot, "message": message,
            })
        if TRADING_MODE == "demo":
            _safe_update_demo_test_state(status="uncertain", reconciliation_message=message)
        return OrderOutcome("uncertain", result=result, request=request, volume=volume, risk_amount=risk_amount, message=message, conservative_risk=conservative_risk_record)
    if not math.isfinite(float(position.price_open)) or float(position.price_open) <= 0:
        if ENABLE_CONSERVATIVE_RISK:
            _lock_conservative_risk("filled_position_price_invalid", {
                "symbol": symbol, "direction": direction, "broker_send_started": True,
                "order_ticket": int(getattr(result, "order", 0) or 0),
                "position_ticket": int(getattr(position, "ticket", 0) or 0),
                "response": result_snapshot,
            })
        if TRADING_MODE == "demo":
            _safe_update_demo_test_state(
                status="uncertain",
                position_ticket=int(position.ticket),
                reconciliation_message="precio de entrada de posición inválido",
            )
        return OrderOutcome("uncertain", result=result, request=request, position=position, volume=volume, risk_amount=risk_amount, message="precio de entrada de posición inválido", conservative_risk=conservative_risk_record)

    if ENABLE_DEMO_TIME_LIMIT:
        try:
            if not _safe_update_demo_test_state(time_limit_position_candidate=int(position.ticket)):
                raise ValueError("time_limit_position_candidate_not_persisted")
            timing = _time_limit_controller().register_opening(get_demo_test_state(), position)
            if not _safe_update_demo_test_state(position_ticket=timing["ticket"],
                                                confirmed_fill_utc=timing["fill_utc"]):
                raise ValueError("time_limit_opening_state_not_persisted")
        except (OSError, ValueError, sqlite3.Error, TypeError, KeyError, AttributeError, RuntimeError) as exc:
            _lock_conservative_risk("time_limit_opening_unverified", {
                "symbol": symbol, "broker_send_started": True, "response": result_snapshot,
                "reason": str(exc),
            })
            return OrderOutcome("uncertain", result=result, request=request, volume=volume,
                                message="fill temporal sin identidad u hora reconciliada; requiere intervención",
                                conservative_risk=conservative_risk_record)

    if ENABLE_MULTI_DEMO:
        try:
            multi_demo.identity(mt5)
            ownership = multi_demo.confirm_fill(
                mt5, position, int(getattr(result, "order", 0) or 0), BOT_MAGIC,
                multi_plan, execution_costs, multi_demo.now_utc(),
            )
        except Exception as exc:
            _lock_conservative_risk("multi_fill_unverified", {
                "symbol": symbol, "broker_send_started": True, "response": result_snapshot, "reason": str(exc),
            })
            return OrderOutcome("uncertain", result=result, request=request,
                                message="fill sin atribución comprobada; se requiere conciliación")
    pending["position_ticket"] = int(position.ticket)
    pending["sl"] = float(getattr(position, "sl", 0) or request["sl"])
    pending["tp"] = float(getattr(position, "tp", 0) or request["tp"])
    try:
        _save_pending(symbol, pending)
    except Exception as exc:
        if ENABLE_CONSERVATIVE_RISK:
            _lock_conservative_risk("position_identifier_state_write_failed", {
                "symbol": symbol, "direction": direction, "broker_send_started": True,
                "order_ticket": int(getattr(result, "order", 0) or 0),
                "position_ticket": int(getattr(position, "ticket", 0) or 0),
                "error": str(exc), "response": result_snapshot,
            })
        return OrderOutcome("uncertain", result=result, request=request, position=position,
                            volume=float(getattr(position, "volume", volume)), risk_amount=risk_amount,
                            initial_risk=abs(float(position.price_open) - float(request["sl"])),
                            message="posición identificada pero estado persistente falló",
                            conservative_risk=conservative_risk_record)
    if not ENABLE_MULTI_DEMO:
        position = _ensure_position_protection(position, direction, request["sl"], request["tp"])
    actual_sl = float(getattr(position, "sl", 0) or 0)
    actual_tp = float(getattr(position, "tp", 0) or 0)
    if actual_sl <= 0 or actual_tp <= 0:
        planned_risk = abs(float(position.price_open) - float(request["sl"]))
        if ENABLE_CONSERVATIVE_RISK:
            conservative_risk_record = {
                **(conservative_risk_record or {}),
                "post_fill": {"status": "protection_unconfirmed", "actual_sl": actual_sl, "actual_tp": actual_tp},
            }
            pending.update({"status": "protection_unconfirmed", "conservative_risk": conservative_risk_record})
            try:
                _save_pending(symbol, pending)
            except Exception:
                logger.exception("No se pudo persistir la protección ausente; se conserva el bloqueo")
            _lock_conservative_risk("fill_without_confirmed_sl_tp", {
                "symbol": symbol, "direction": direction, "broker_send_started": True,
                "order_ticket": int(getattr(result, "order", 0) or 0),
                "deal_ticket": int(getattr(result, "deal", 0) or 0),
                "position_ticket": int(getattr(position, "ticket", 0) or 0),
                "sizing": conservative_risk_record, "response": result_snapshot,
            })
            if TRADING_MODE == "demo":
                _safe_update_demo_test_state(
                    status="filled_unprotected" if retcode == mt5.TRADE_RETCODE_DONE else "partial_unprotected",
                    position_ticket=int(position.ticket), current_sl=actual_sl, current_tp=actual_tp,
                    protection_confirmed=False, entry_protection_failure=True,
                    entry_result=result_snapshot,
                )
            return OrderOutcome(
                "uncertain", result=result, request=request, position=position,
                volume=float(getattr(position, "volume", volume)), initial_risk=planned_risk if planned_risk > 0 else None,
                risk_amount=risk_amount, message="MT5 no confirmó SL/TP; nuevas entradas bloqueadas y se requiere intervención",
                protection_confirmed=False, conservative_risk=conservative_risk_record,
            )
        emergency_result, emergency_message = _emergency_close_position(position)
        if TRADING_MODE == "demo":
            _safe_update_demo_test_state(
                position_ticket=int(position.ticket),
                current_sl=actual_sl,
                current_tp=actual_tp,
                protection_confirmed=False,
                entry_protection_failure=True,
                entry_result=result_snapshot,
            )
        return OrderOutcome(
            "uncertain", result=result, request=request, position=position,
            volume=float(getattr(position, "volume", volume)),
            initial_risk=planned_risk if planned_risk > 0 else None,
            risk_amount=risk_amount,
            message=(
                "MT5 no confirmó SL y TP; se intentó un único cierre de emergencia: "
                f"{emergency_message}"
            ),
            emergency_result=emergency_result,
            protection_confirmed=False,
            conservative_risk=conservative_risk_record,
        )
    initial_risk = abs(float(position.price_open) - actual_sl)
    if initial_risk <= 0 or not math.isfinite(initial_risk):
        if ENABLE_CONSERVATIVE_RISK:
            _lock_conservative_risk("confirmed_position_initial_stop_distance_invalid", {
                "symbol": symbol, "direction": direction, "broker_send_started": True,
                "order_ticket": int(getattr(result, "order", 0) or 0),
                "position_ticket": int(getattr(position, "ticket", 0) or 0),
                "response": result_snapshot,
            })
        if TRADING_MODE == "demo":
            _safe_update_demo_test_state(
                status="uncertain",
                position_ticket=int(position.ticket),
                current_sl=actual_sl,
                current_tp=actual_tp,
                protection_confirmed=True,
                reconciliation_message="riesgo inicial de posición inválido",
            )
        return OrderOutcome("uncertain", result=result, request=request, position=position, volume=volume, risk_amount=risk_amount, message="riesgo inicial de posición inválido")

    if ENABLE_CONSERVATIVE_RISK:
        try:
            assessment = reconcile_order_fill(
                mt5,
                symbol=symbol,
                direction=direction,
                order_result=result,
                requested_volume=volume,
                requested_sl=request["sl"],
                requested_tp=request["tp"],
                risk_budget_money=float(conservative_decision.risk_budget_money),
                aggregate_risk_remaining_money=float(risk_budget),
                stop_slippage_points=float(CONSERVATIVE_RISK_STOP_SLIPPAGE_POINTS[symbol]),
                costs=execution_costs if ENABLE_MULTI_DEMO else CONSERVATIVE_RISK_EXECUTION_COSTS[symbol],
                bot_magic=BOT_MAGIC,
                preexisting_same_symbol_positions=len(existing),
            )
        except Exception as exc:
            _lock_conservative_risk("post_fill_risk_reconciliation_exception", {
                "symbol": symbol, "direction": direction, "broker_send_started": True,
                "order_ticket": int(getattr(result, "order", 0) or 0),
                "deal_ticket": int(getattr(result, "deal", 0) or 0),
                "position_ticket": int(getattr(position, "ticket", 0) or 0),
                "actual_volume": float(getattr(position, "volume", 0) or 0),
                "actual_entry_price": float(getattr(position, "price_open", 0) or 0),
                "actual_sl": float(getattr(position, "sl", 0) or 0),
                "actual_tp": float(getattr(position, "tp", 0) or 0),
                "response": result_snapshot, "error": str(exc),
            })
            return OrderOutcome(
                "uncertain", result=result, request=request, position=position,
                volume=float(getattr(position, "volume", volume)), initial_risk=initial_risk,
                risk_amount=risk_amount, message="falló la reconciliación post-fill; nuevas entradas bloqueadas",
                protection_confirmed=True, conservative_risk=conservative_risk_record,
            )
        conservative_risk_record = {
            **(conservative_risk_record or {}),
            "post_fill": assessment.record(),
        }
        if ENABLE_MULTI_DEMO:
            if assessment.position_ticket != position.ticket:
                _lock_conservative_risk("multi_post_fill_position_mismatch", {
                    "symbol": symbol, "broker_send_started": True, "response": result_snapshot,
                })
                return OrderOutcome("uncertain", result=result, request=request,
                                    message="no coincide la posición conciliada")
            conservative_risk_record["multi_demo"] = ownership
        if assessment.status not in ("within_budget", "partial_within_budget"):
            _lock_conservative_risk("post_fill_reconciliation_" + assessment.status, {
                "symbol": symbol, "direction": direction, "broker_send_started": True,
                "order_ticket": int(getattr(result, "order", 0) or 0),
                "deal_ticket": int(getattr(result, "deal", 0) or 0),
                "position_ticket": int(getattr(position, "ticket", 0) or 0),
                "sizing": conservative_risk_record,
                "response": result_snapshot,
            })
            pending.update({
                "status": "conservative_risk_" + assessment.status,
                "conservative_risk": conservative_risk_record,
                "position_ticket": int(position.ticket),
                "sl": actual_sl,
                "tp": actual_tp,
            })
            try:
                _save_pending(symbol, pending)
            except Exception:
                logger.exception("No se pudo persistir el resultado post-fill; bloqueo conservador activo")
            if TRADING_MODE == "demo":
                _safe_update_demo_test_state(
                    status="partial_protected" if retcode == mt5.TRADE_RETCODE_DONE_PARTIAL else "filled_protected",
                    position_ticket=int(position.ticket),
                    order_ticket=int(getattr(result, "order", 0) or 0),
                    deal_ticket=int(getattr(result, "deal", 0) or 0),
                    initial_risk=initial_risk,
                    sl_initial=actual_sl,
                    tp_initial=actual_tp,
                    protection_confirmed=True,
                    conservative_risk=conservative_risk_record,
                    risk_reconciliation=assessment.record(),
                )
            return OrderOutcome(
                "uncertain", result=result, request=request, position=position,
                volume=float(getattr(position, "volume", volume)), initial_risk=initial_risk,
                risk_amount=risk_amount, message="post-fill conservador no conciliado; entradas bloqueadas",
                protection_confirmed=True, conservative_risk=conservative_risk_record,
            )

    pending["position_ticket"] = int(position.ticket)
    pending["sl"] = actual_sl
    pending["tp"] = actual_tp
    if conservative_risk_record is not None:
        pending["conservative_risk"] = conservative_risk_record
        pending["risk_budget_money"] = conservative_decision.risk_budget_money
        pending["risk_effective_money"] = conservative_risk_record["post_fill"]["risk_estimate_money"]
        pending["risk_currency"] = conservative_risk_record["post_fill"]["account_currency"]
        pending["risk_initial_price_distance"] = initial_risk
    try:
        _save_pending(symbol, pending)
    except Exception as exc:
        if ENABLE_CONSERVATIVE_RISK:
            _lock_conservative_risk("final_position_state_write_failed", {
                "symbol": symbol, "direction": direction, "broker_send_started": True,
                "order_ticket": int(getattr(result, "order", 0) or 0),
                "position_ticket": int(getattr(position, "ticket", 0) or 0),
                "risk": conservative_risk_record, "error": str(exc),
            })
        return OrderOutcome(
            "uncertain", result=result, request=request, position=position,
            volume=float(getattr(position, "volume", volume)), initial_risk=initial_risk,
            risk_amount=risk_amount, message="estado final de la posición no persistido",
            protection_confirmed=True, conservative_risk=conservative_risk_record,
        )
    status = "filled" if retcode == mt5.TRADE_RETCODE_DONE else "partial"
    if ENABLE_CONSERVATIVE_RISK:
        try:
            finalized = _finalize_conservative_risk_state(
                status="fill_reconciled_within_budget",
                broker_send_started=False,
                order_ticket=int(getattr(result, "order", 0) or 0),
                deal_ticket=int(getattr(result, "deal", 0) or 0),
                position_ticket=int(position.ticket),
                risk_budget_money=conservative_decision.risk_budget_money,
                risk_effective_money=conservative_risk_record["post_fill"]["risk_estimate_money"],
                risk_currency=conservative_risk_record["post_fill"]["account_currency"],
                response=result_snapshot,
                reconciled_at_utc=datetime.now(timezone.utc).isoformat(),
            )
        except Exception:
            finalized = False
            logger.exception("No se pudo persistir el riesgo real reconciliado")
        if not finalized:
            _lock_conservative_risk("fill_risk_state_finalization_failed", {
                "symbol": symbol, "direction": direction, "broker_send_started": True,
                "order_ticket": int(getattr(result, "order", 0) or 0),
                "position_ticket": int(position.ticket), "risk": conservative_risk_record,
            })
            return OrderOutcome(
                "uncertain", result=result, request=request, position=position,
                volume=float(getattr(position, "volume", volume)), initial_risk=initial_risk,
                risk_amount=risk_amount, message="riesgo fill conciliado pero estado de riesgo no finalizado",
                protection_confirmed=True, conservative_risk=conservative_risk_record,
            )
    if TRADING_MODE == "demo":
        state_status = "filled_protected" if status == "filled" else "partial_protected"
        _safe_update_demo_test_state(
            status=state_status,
            position_ticket=int(position.ticket),
            order_ticket=int(getattr(result, "order", 0) or 0),
            deal_ticket=int(getattr(result, "deal", 0) or 0),
            initial_risk=initial_risk,
            sl_initial=actual_sl,
            tp_initial=actual_tp,
            current_sl=actual_sl,
            current_tp=actual_tp,
            protection_confirmed=True,
            conservative_risk=conservative_risk_record,
            risk_reconciliation=(conservative_risk_record or {}).get("post_fill"),
        )
    return OrderOutcome(
        status, result, request, position, float(position.volume),
        initial_risk, risk_amount, "", protection_confirmed=True,
        conservative_risk=conservative_risk_record,
    )


def has_mt5_position(symbol):
    positions = mt5.positions_get(symbol=symbol)
    if positions is None:
        return True  # Fail closed when MT5 cannot confirm absence.
    return len(positions) > 0
