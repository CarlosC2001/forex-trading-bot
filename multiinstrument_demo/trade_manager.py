import csv
import os
import json
import math
from datetime import datetime, timezone

import MetaTrader5 as mt5
import multi_demo

from config import (BOT_MAGIC, ENABLE_CONSERVATIVE_RISK, ENABLE_DEMO_TIME_LIMIT,
                    ENABLE_MULTI_DEMO, POSITION_RISK_STATE_FILE, STRATEGY_CONFIG, _account_state_path)
from csv_storage import TRADE_COLUMNS, ensure_csv_schema


# ==========================================================
# ARCHIVOS
# ==========================================================

TRADES_FILE = _account_state_path("trades.csv")
RISK_FILE = POSITION_RISK_STATE_FILE


ensure_csv_schema(TRADES_FILE, TRADE_COLUMNS)


# ==========================================================
# OPERACIONES ABIERTAS
# ==========================================================

open_trades = []


# ==========================================================
# CARGAR RIESGOS INICIALES
# ==========================================================

def load_initial_risks():

    if not os.path.exists(RISK_FILE):
        return {}

    try:

        with open(
            RISK_FILE,
            "r",
            encoding="utf-8"
        ) as file:

            value = json.load(file)
            if not isinstance(value, dict):
                raise ValueError("risk_data.json debe contener un objeto JSON")
            return value

    except (OSError, ValueError, json.JSONDecodeError) as e:

        print(
            "ERROR CARGANDO RIESGOS:",
            e
        )

        return {}


# ==========================================================
# GUARDAR RIESGOS INICIALES
# ==========================================================

def save_initial_risks():

    data = {}

    for trade in open_trades:

        ticket = str(
            trade["position_ticket"]
        )

        data[ticket] = {
            "initial_risk": trade.get(
                "initial_risk",
                0
            ),

            "sl_initial": trade.get(
                "sl_initial",
                0
            ),

            "tp_initial": trade.get(
                "tp_initial",
                0
            ),
        }
        if isinstance(trade.get("conservative_risk"), dict):
            data[ticket]["conservative_risk"] = trade["conservative_risk"]

    try:

        temporary = f"{RISK_FILE}.tmp"
        with open(temporary, "w", encoding="utf-8") as file:
            json.dump(data, file, indent=4)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, RISK_FILE)
        return True

    except Exception as e:

        print(
            "ERROR GUARDANDO RIESGOS:",
            e
        )
        return False


# ==========================================================
# AGREGAR OPERACION
# ==========================================================

def add_trade(trade):

    # Evitar duplicados por ticket
    ticket = trade.get(
        "position_ticket"
    )

    if ticket is None:
        print("ERROR: no se puede registrar una operación sin ticket")
        return False
    try:
        initial_risk = float(trade.get("initial_risk", 0) or 0)
    except (TypeError, ValueError):
        initial_risk = 0
    if not math.isfinite(initial_risk) or initial_risk <= 0:
        print(f"ERROR: riesgo inicial inválido para ticket {ticket}")
        return False

    if ENABLE_CONSERVATIVE_RISK and not isinstance(trade.get("conservative_risk"), dict):
        try:
            from order_manager import _lock_conservative_risk
            _lock_conservative_risk("trade_registration_missing_conservative_risk", {
                "symbol": trade.get("pair"),
                "position_ticket": ticket,
                "broker_send_started": True,
            })
        except Exception:
            print("ERROR: riesgo conservador ausente; no se pudo persistir el bloqueo")
        print(f"ERROR: falta riesgo monetario conservador para ticket {ticket}")
        return False

    for existing_trade in open_trades:

        if existing_trade.get(
            "position_ticket"
        ) == ticket:

            print(
                f"TRADE YA EXISTE | Ticket={ticket}"
            )

            return True

    open_trades.append(
        trade
    )

    risks_saved = save_initial_risks()

    print(
        f"TRADE AGREGADO | "
        f"{trade['pair']} | "
        f"Ticket={ticket} | "
        f"OPEN={len(open_trades)}"
    )

    print(
        "TOTAL OPEN TRADES:",
        len(open_trades)
    )
    return risks_saved


# ==========================================================
# ACTUALIZAR METRICAS DE LA OPERACION
# ==========================================================

def update_trade_metrics(
    trade,
    position,
    tick=None,
):

    symbol = trade["pair"]

    entry = trade["entry"]

    initial_risk = trade.get(
        "initial_risk",
        0
    )

    if initial_risk <= 0:
        return

    if tick is None:
        tick = mt5.symbol_info_tick(symbol)

    if tick is None:
        return

    # ======================================================
    # BUY
    # ======================================================

    if position.type == mt5.POSITION_TYPE_BUY:

        current_price = tick.bid

        profit_distance = (
            current_price -
            entry
        )

        # Máximo precio alcanzado
        if current_price > trade.get(
            "max_price",
            entry
        ):

            trade["max_price"] = (
                current_price
            )

        # Mínimo precio
        if current_price < trade.get(
            "min_price",
            entry
        ):

            trade["min_price"] = (
                current_price
            )

    # ======================================================
    # SELL
    # ======================================================

    else:

        current_price = tick.ask

        profit_distance = (
            entry -
            current_price
        )

        # Mínimo precio = mayor beneficio
        if current_price < trade.get(
            "min_price",
            entry
        ):

            trade["min_price"] = (
                current_price
            )

        # Máximo precio
        if current_price > trade.get(
            "max_price",
            entry
        ):

            trade["max_price"] = (
                current_price
            )

    # ======================================================
    # R ACTUAL
    # ======================================================

    profit_r = (
        profit_distance /
        initial_risk
    )

    # ======================================================
    # MAX R
    # ======================================================

    previous_max_r = trade.get(
        "max_profit_R",
        0
    )

    if profit_r > previous_max_r:

        trade["max_profit_R"] = (
            profit_r
        )

    # ======================================================
    # MAX BENEFICIO MONETARIO
    # ======================================================

    current_profit = (
        position.profit
    )

    previous_max_profit = (
        trade.get(
            "max_profit",
            0
        )
    )

    if current_profit > previous_max_profit:

        trade["max_profit"] = (
            current_profit
        )

    # ======================================================
    # ULTIMO SL / TP REAL
    # ======================================================

    trade["last_sl"] = (
        position.sl
    )

    trade["last_tp"] = (
        position.tp
    )
# ==========================================================
# BUSCAR OPERACION CERRADA
# ==========================================================

def get_closed_position(ticket, deals=None):

    if deals is None:
        deals = mt5.history_deals_get(position=ticket)

    if deals is None:

        error = mt5.last_error()

        print(
            f"ERROR HISTORIAL MT5 | "
            f"Ticket={ticket} | "
            f"{error}"
        )

        return None

    if len(deals) == 0:

        return None

    # ======================================================
    # BUSCAR DEALS DE SALIDA
    # ======================================================

    exit_deals = []

    for deal in deals:

        if deal.entry == mt5.DEAL_ENTRY_OUT:

            exit_deals.append(
                deal
            )

    if not exit_deals:

        return None

    # ======================================================
    # ORDENAR POR HORA
    # ======================================================

    exit_deals.sort(
        key=lambda x: x.time
    )

    # ======================================================
    # ULTIMO DEAL DE SALIDA
    # ======================================================

    return exit_deals[-1]


# ==========================================================
# CALCULAR BENEFICIO TOTAL REAL
# ==========================================================

def get_total_deal_profit(ticket, deals=None):

    if deals is None:
        deals = mt5.history_deals_get(position=ticket)

    if deals is None:
        return None

    total = 0.0

    for deal in deals:

        # La comisión puede cobrarse en el deal de entrada; sumamos todas las
        # partes de la posición para que el neto incluya costes de entrada y salida.
        total += (
            getattr(deal, "profit", 0.0)
            +
            getattr(
                deal,
                "swap",
                0.0
            )
            +
            getattr(
                deal,
                "commission",
                0.0
            )
            + (float(getattr(deal, "fee", 0.0) or 0.0) if ENABLE_MULTI_DEMO else 0.0)
        )

    return round(
        total,
        2
    )


def get_average_exit_price(deals):
    exits = [deal for deal in deals if deal.entry == mt5.DEAL_ENTRY_OUT]
    total_volume = sum(float(getattr(deal, "volume", 0) or 0) for deal in exits)
    if not exits or total_volume <= 0:
        return None
    return sum(
        float(deal.price) * float(getattr(deal, "volume", 0) or 0)
        for deal in exits
    ) / total_volume


# ==========================================================
# DETERMINAR MOTIVO DE CIERRE
# ==========================================================

def get_close_reason(
    deal,
    trade
):

    reason = getattr(
        deal,
        "reason",
        None
    )

    # ======================================================
    # STOP LOSS
    # ======================================================

    if reason == mt5.DEAL_REASON_SL:

        return "SL"

    # ======================================================
    # TAKE PROFIT
    # ======================================================

    if reason == mt5.DEAL_REASON_TP:

        return "TP"

    # ======================================================
    # CIERRE MANUAL / EXPERTO / OTRO
    # ======================================================

    if reason == mt5.DEAL_REASON_CLIENT:

        return "MANUAL"

    if reason == mt5.DEAL_REASON_MOBILE:

        return "MANUAL"

    if reason == mt5.DEAL_REASON_WEB:

        return "MANUAL"

    if reason == mt5.DEAL_REASON_EXPERT:

        return "EXPERT"

    # ======================================================
    # FALLBACK POR PRECIO
    # ======================================================

    close_price = deal.price

    final_sl = trade.get(
        "last_sl",
        trade.get(
            "sl_initial",
            0
        )
    )

    final_tp = trade.get(
        "last_tp",
        trade.get(
            "tp_initial",
            0
        )
    )

    symbol = trade["pair"]

    # ======================================================
    # TOLERANCIA
    # ======================================================

    if symbol in (
        "XAUUSD",
        "BTCUSD"
    ):

        tolerance = 2.0

    elif symbol == "USDJPY":

        tolerance = 0.05

    else:

        tolerance = 0.0005

    # ======================================================
    # COMPROBAR SL
    # ======================================================

    if final_sl > 0:

        if abs(
            close_price
            - final_sl
        ) <= tolerance:

            return "SL"

    # ======================================================
    # COMPROBAR TP
    # ======================================================

    if final_tp > 0:

        if abs(
            close_price
            - final_tp
        ) <= tolerance:

            return "TP"

    # ======================================================
    # OTRO
    # ======================================================

    return "OTRO"


# ==========================================================
# CHECK TRADES
# ==========================================================

def check_trades(df=None, pair=None, positions_snapshot=None, ticks=None):

    completed = []
    if positions_snapshot is None:
        positions_snapshot = mt5.positions_get()
    if positions_snapshot is None:
        print("ERROR: no se pudo consultar posiciones; se conserva el estado abierto")
        return
    positions_by_ticket = {position.ticket: position for position in positions_snapshot}

    # ======================================================
    # RECORRER OPERACIONES ABIERTAS
    # ======================================================

    for trade in list(
        open_trades
    ):

        if pair is not None and trade["pair"] != pair:

            continue

        ticket = trade[
            "position_ticket"
        ]

        # ==================================================
        # BUSCAR POSICION ACTIVA
        # ==================================================

        position = positions_by_ticket.get(ticket)

        # ==================================================
        # POSICION TODAVIA ABIERTA
        # ==================================================

        if position is not None:

            update_trade_metrics(
                trade,
                position,
                (ticks or {}).get(trade["pair"]),
            )

            continue

        # ==================================================
        # POSICION YA CERRADA
        # ==================================================

        owner = (trade.get("conservative_risk") or {}).get("multi_demo") if ENABLE_MULTI_DEMO else None
        if ENABLE_MULTI_DEMO and not owner:
            continue
        deals = mt5.history_deals_get(position=owner["position_id"] if owner else ticket)
        if deals is None:
            continue
        if owner:
            try:
                multi_demo.identity(mt5)
                deal, closed_utc = multi_demo.closed_position(
                    mt5, owner, deals, BOT_MAGIC, multi_demo.now_utc(),
                )
            except (OSError, RuntimeError, AttributeError, KeyError, TypeError, ValueError, OverflowError):
                continue
        else:
            deal = get_closed_position(ticket, deals)
            closed_utc = datetime.fromtimestamp(deal.time, tz=timezone.utc) if deal else None

        if deal is None:

            # Puede existir un pequeño retraso
            # entre el cierre y la aparición
            # del deal en el historial.

            continue

        # ==================================================
        # PRECIO DE CIERRE
        # ==================================================

        close_price = get_average_exit_price(deals)
        if close_price is None:
            close_price = deal.price

        # ==================================================
        # BENEFICIO TOTAL
        # ==================================================

        total_profit = (
            get_total_deal_profit(ticket, deals)
        )

        if total_profit is None:

            total_profit = getattr(
                deal,
                "profit",
                0.0
            )

        profit = round(
            total_profit,
            2
        )

        # ==================================================
        # R OBTENIDO
        # ==================================================

        initial_risk = trade.get(
            "initial_risk",
            0
        )

        if initial_risk > 0:

            if trade["signal"] == "BUY":

                profit_distance = (
                    close_price
                    - trade["entry"]
                )

            else:

                profit_distance = (
                    trade["entry"]
                    - close_price
                )

            r_obtenido = (
                profit_distance
                / initial_risk
            )

        else:

            r_obtenido = 0

        r_obtenido = round(
            r_obtenido,
            2
        )

        # ==================================================
        # ACTUALIZAR MÉTRICAS CON EL PRECIO DE CIERRE
        # ==================================================
        #
        # El cierre también cuenta para MAX R y MAX PROFIT.
        # Esto evita que:
        #
        # R OBTENIDO = 2.16
        # MAX R      = 2.04
        #
        # ==================================================

        if initial_risk > 0:

            # --------------------------------------------------
            # ACTUALIZAR PRECIO MÁXIMO / MÍNIMO
            # --------------------------------------------------

            if trade["signal"] == "BUY":

                if close_price > trade.get(
                    "max_price",
                    trade["entry"]
                ):

                    trade["max_price"] = close_price

            else:

                if close_price < trade.get(
                    "min_price",
                    trade["entry"]
                ):

                    trade["min_price"] = close_price

            # --------------------------------------------------
            # EL R DEL CIERRE TAMBIÉN CUENTA COMO MÁXIMO
            # --------------------------------------------------

            if r_obtenido > trade.get(
                "max_profit_R",
                0
            ):

                trade["max_profit_R"] = r_obtenido


        # ==================================================
        # EL PROFIT FINAL TAMBIÉN CUENTA COMO MÁXIMO
        # ==================================================

        if profit > trade.get(
            "max_profit",
            0
        ):

            trade["max_profit"] = profit


        # ==================================================
        # MOTIVO DE CIERRE
        # ==================================================

        reason = get_close_reason(
            deal,
            trade
        )


        # ==================================================
        # RESULTADO
        # ==================================================

        if profit > 0:

            resultado = "GANADORA"

        elif profit < 0:

            resultado = "PERDEDORA"

        else:

            resultado = "EMPATE"

        # ==================================================
        # FECHAS
        # ==================================================

        open_time = trade.get(
            "open_time"
        )

        if isinstance(
            open_time,
            datetime
        ):

            fecha_apertura = (
                open_time.strftime(
                    "%Y-%m-%d %H:%M:%S %z"
                )
            )

        else:

            fecha_apertura = ""

        fecha_cierre = closed_utc.strftime("%Y-%m-%d %H:%M:%S %z")

        # ==================================================
        # MOSTRAR INFORMACION
        # ==================================================

        print()
        print("=" * 60)
        print("TRADE CERRADO")
        print("=" * 60)

        print(
            "ACTIVO:",
            trade["pair"]
        )

        print(
            "TICKET:",
            ticket
        )

        print(
            "SEÑAL:",
            trade["signal"]
        )

        print(
            "ENTRADA:",
            trade["entry"]
        )

        print(
            "PRECIO CIERRE:",
            close_price
        )

        print(
            "RESULTADO:",
            resultado
        )

        print(
            "MOTIVO:",
            reason
        )

        print(
            "PROFIT:",
            profit
        )

        print(
            "RIESGO 1R:",
            initial_risk
        )

        print(
            "R OBTENIDO:",
            r_obtenido
        )

        print(
            "MAX PROFIT:",
            round(
                trade.get(
                    "max_profit",
                    0
                ),
                2
            )
        )

        print(
            "MAX R:",
            round(
                trade.get(
                    "max_profit_R",
                    0
                ),
                2
            )
        )

        print(
            "SL FINAL:",
            trade.get(
                "last_sl",
                0
            )
        )

        print(
            "TP FINAL:",
            trade.get(
                "last_tp",
                0
            )
        )

        print("=" * 60)

        # ==================================================
        # GUARDAR CSV
        # ==================================================

        with open(
            TRADES_FILE,
            "a",
            newline="",
            encoding="utf-8"
        ) as file:

            writer = csv.writer(
                file
            )

            writer.writerow([

                fecha_apertura,

                fecha_cierre,

                trade["pair"],

                trade["signal"],

                ticket,

                trade["entry"],

                trade.get(
                    "sl_initial",
                    0
                ),

                trade.get(
                    "tp_initial",
                    0
                ),

                trade.get(
                    "last_sl",
                    0
                ),

                trade.get(
                    "last_tp",
                    0
                ),

                close_price,

                resultado,

                reason,

                profit,

                initial_risk,

                r_obtenido,

                round(
                    trade.get(
                        "max_profit",
                        0
                    ),
                    2
                ),

                round(
                    trade.get(
                        "max_profit_R",
                        0
                    ),
                    2
                ),

                trade.get(
                    "max_price",
                    trade["entry"]
                ),

                trade.get(
                    "min_price",
                    trade["entry"]
                ),

                trade.get(
                    "confidence",
                    0
                ),

                trade.get(
                    "adx",
                    0
                ),

                trade.get(
                    "rsi",
                    0
                ),

                trade.get(
                    "score",
                    0
                ),

                trade.get("legacy_extra", "")
            ])

        try:
            from order_manager import record_demo_test_close
            record_demo_test_close(ticket, profit, reason, fecha_cierre)
            if owner:
                multi_demo.settle_stop(owner["position_id"])
        except Exception as exc:
            print(f"ERROR REGISTRANDO CIERRE EN ESTADO DEMO: {exc}")

        # ==================================================
        # MARCAR COMO COMPLETADA
        # ==================================================

        completed.append(
            trade
        )

    # ======================================================
    # ELIMINAR OPERACIONES CERRADAS
    # ======================================================

    for trade in completed:

        if trade in open_trades:

            open_trades.remove(
                trade
            )

    # ======================================================
    # ACTUALIZAR RIESGOS
    # ======================================================

    if completed:
        save_initial_risks()


# ==========================================================
# EXISTE OPERACION ABIERTA
# ==========================================================

def has_open_trade(pair):

    for trade in open_trades:

        if trade["pair"] == pair:

            return True

    return False


# ==========================================================
# RESTAURAR POSICIONES DE MT5
# ==========================================================

def restore_open_positions():
    positions = mt5.positions_get()
    if positions is None:
        print("ERROR: no se pudo consultar MT5; recuperación cancelada")
        return False

    recovery_complete = True
    saved_risks = load_initial_risks()
    pending = {}
    try:
        from order_manager import get_pending_orders, verified_demo_managed_position, verified_multi_position
        pending = get_pending_orders()
    except Exception:
        print("ERROR: no se pudo leer el estado de órdenes inciertas")
        if ENABLE_DEMO_TIME_LIMIT or ENABLE_MULTI_DEMO:
            return False
        recovery_complete = False
    if "__STATE_ERROR__" in pending:
        recovery_complete = False

    recovered = []
    recovered_pending = []
    positions_by_symbol = {}
    for position in positions:
        if getattr(position, "magic", None) == BOT_MAGIC:
            positions_by_symbol.setdefault(position.symbol, []).append(position)

    for pos in positions:
        # El gestor solo adopta posiciones que pertenecen a este bot.
        if getattr(pos, "magic", None) != BOT_MAGIC or pos.symbol not in STRATEGY_CONFIG:
            continue
        timed = None
        if ENABLE_MULTI_DEMO:
            timed = verified_multi_position(pos)
            if timed is None:
                print(f"ALERTA: ticket {pos.ticket} sin atribución multiinstrumento")
                recovery_complete = False
                continue
        if ENABLE_DEMO_TIME_LIMIT:
            timed = verified_demo_managed_position(pos)
            if timed is None:
                print(f"ALERTA: ticket {pos.ticket} sin atribución verificada al intento DEMO")
                recovery_complete = False
                continue
        existing_trade = next(
            (t for t in open_trades if t.get("position_ticket") == pos.ticket),
            None,
        )
        if existing_trade is not None:
            if (
                float(existing_trade.get("initial_risk", 0) or 0) <= 0
                or float(getattr(pos, "sl", 0) or 0) <= 0
                or float(getattr(pos, "tp", 0) or 0) <= 0
            ):
                recovery_complete = False
            continue

        signal = "BUY" if pos.type == mt5.POSITION_TYPE_BUY else "SELL"
        saved_data = saved_risks.get(str(pos.ticket), {})
        pending_data = pending.get(pos.symbol, {})
        pending_matches = False
        if (
            pending_data
            and pending_data.get("direction") == signal
            and pending_data.get("status") in ("submitted", "filled", "partial", "uncertain")
        ):
            order = pending_data.get("order")
            position_ticket = pending_data.get("position_ticket")
            identifier = getattr(pos, "identifier", None)
            pending_matches = (
                pos.ticket in (position_ticket, order)
                or identifier in (position_ticket, order)
            ) and bool(position_ticket or order)

            # order_send puede devolver None después de que el servidor haya
            # aceptado la orden. En ese caso el estado persistido sigue como
            # "submitted" y no hay ticket que comparar. Solo se reconcilia
            # cuando hay una única posición del bot en el símbolo y coinciden
            # lado, hora de apertura y volumen solicitado (incluye llenados
            # parciales); así puede recuperarse el SL original sin inferirlo
            # del SL actual, que pudo moverse por BE/Trailing.
            if (not ENABLE_DEMO_TIME_LIMIT and not ENABLE_MULTI_DEMO and not pending_matches
                    and len(positions_by_symbol.get(pos.symbol, [])) == 1):
                try:
                    created_at = datetime.fromisoformat(pending_data["created_at_utc"])
                    if created_at.tzinfo is None:
                        created_at = created_at.replace(tzinfo=timezone.utc)
                    opened_at = datetime.fromtimestamp(float(pos.time), tz=timezone.utc)
                    requested_volume = float(pending_data["requested_volume"])
                    position_volume = float(pos.volume)
                    pending_matches = (
                        opened_at.timestamp() >= created_at.timestamp() - 2
                        and math.isfinite(requested_volume)
                        and math.isfinite(position_volume)
                        and 0 < position_volume <= requested_volume + 1e-9
                    )
                except (KeyError, OSError, OverflowError, TypeError, ValueError):
                    pending_matches = False

        try:
            initial_risk = float(saved_data.get("initial_risk", 0) or 0)
            sl_initial = float(saved_data.get("sl_initial", 0) or 0)
            tp_initial = float(saved_data.get("tp_initial", 0) or 0)
        except (TypeError, ValueError):
            initial_risk, sl_initial, tp_initial = 0.0, 0.0, 0.0

        if initial_risk <= 0 and pending_matches:
            try:
                sl_initial = float(pending_data.get("sl", 0) or 0)
                tp_initial = float(pending_data.get("tp", 0) or 0)
                initial_risk = abs(float(pos.price_open) - sl_initial)
            except (TypeError, ValueError):
                initial_risk = 0.0

        # Si falta el riesgo original, no se reconstruye con pos.sl: ese SL
        # pudo haber sido movido por BE/Trailing antes del reinicio.
        if initial_risk <= 0 or sl_initial <= 0:
            initial_risk = 0.0
            sl_initial = float(getattr(pos, "sl", 0) or 0)
            print(f"ADVERTENCIA: riesgo inicial no recuperable para ticket {pos.ticket}; BE/Trailing quedan inactivos")
            recovery_complete = False
        conservative_risk = saved_data.get("conservative_risk")
        pending_conservative_risk = pending_data.get("conservative_risk")
        saved_post_fill = (
            conservative_risk.get("post_fill", {})
            if isinstance(conservative_risk, dict) else {}
        )
        pending_post_fill = (
            pending_conservative_risk.get("post_fill", {})
            if isinstance(pending_conservative_risk, dict) else {}
        )
        if saved_post_fill.get("status") not in ("within_budget", "partial_within_budget"):
            if pending_post_fill.get("status") in ("within_budget", "partial_within_budget"):
                conservative_risk = pending_conservative_risk
        if ENABLE_CONSERVATIVE_RISK:
            post_fill_risk = conservative_risk.get("post_fill", {}) if isinstance(conservative_risk, dict) else {}
            if post_fill_risk.get("status") not in ("within_budget", "partial_within_budget"):
                recovery_complete = False
                try:
                    from order_manager import _lock_conservative_risk
                    _lock_conservative_risk("position_recovery_missing_or_unreconciled_conservative_risk", {
                        "symbol": pos.symbol,
                        "position_ticket": int(pos.ticket),
                        "broker_send_started": True,
                        "conservative_risk": conservative_risk,
                    })
                except Exception:
                    print("ERROR: no se pudo persistir el bloqueo de recuperación conservadora")
        if tp_initial <= 0:
            tp_initial = float(getattr(pos, "tp", 0) or 0)
        if float(getattr(pos, "sl", 0) or 0) <= 0 or float(getattr(pos, "tp", 0) or 0) <= 0:
            print(f"ALERTA: ticket {pos.ticket} sin SL/TP confirmados al recuperar")
            recovery_complete = False

        try:
            open_time = (datetime.fromisoformat(timed["fill_utc"]) if timed is not None
                         else datetime.fromtimestamp(pos.time, tz=timezone.utc))
        except (AttributeError, OSError, OverflowError, TypeError, ValueError):
            open_time = datetime.now(timezone.utc)

        open_trades.append({
            "pair": pos.symbol,
            "position_ticket": pos.ticket,
            "signal": signal,
            "entry": float(pos.price_open),
            "sl": float(getattr(pos, "sl", 0) or 0),
            "tp": float(getattr(pos, "tp", 0) or 0),
            "sl_initial": sl_initial,
            "tp_initial": tp_initial,
            "last_sl": float(getattr(pos, "sl", 0) or 0),
            "last_tp": float(getattr(pos, "tp", 0) or 0),
            "initial_risk": initial_risk,
            "conservative_risk": conservative_risk,
            "confidence": 0,
            "adx": 0,
            "rsi": 0,
            "score": 0,
            "open_time": open_time,
            "max_profit": max(0, float(getattr(pos, "profit", 0) or 0)),
            "max_profit_R": 0,
            "max_price": float(pos.price_open),
            "min_price": float(pos.price_open),
        })
        recovered.append(pos)
        if pending_matches and float(getattr(pos, "sl", 0) or 0) > 0 and float(getattr(pos, "tp", 0) or 0) > 0:
            recovered_pending.append(pos)
        print(f"POSICIÓN DEL BOT RECUPERADA: {pos.symbol} | Ticket={pos.ticket}")

    if ENABLE_MULTI_DEMO:
        tracked = {p.ticket for p in positions} | {t["position_ticket"] for t in open_trades}
        for ticket, data in saved_risks.items():
            if int(ticket) in tracked:
                continue
            risk = data.get("conservative_risk") or {}
            owner = risk.get("multi_demo")
            if not owner:
                recovery_complete = False
                continue
            # Reintroduce the saved operation for the normal close reconciler.
            open_trades.append({
                **data, "position_ticket": int(ticket), "pair": owner["symbol"],
                "signal": owner["direction"], "entry": risk["post_fill"]["entry_price"],
                "open_time": datetime.fromisoformat(owner["fill_utc"]),
            })

    if recovered:
        risks_saved = save_initial_risks()
        if not risks_saved:
            recovery_complete = False
        try:
            from order_manager import finalize_order
            for pos in recovered_pending if risks_saved else []:
                if pos.symbol in pending:
                    finalize_order(pos.symbol, pos.ticket)
        except Exception:
            print("ERROR: la posición fue recuperada pero la orden incierta sigue bloqueada")
            recovery_complete = False
    print(f"TOTAL POSICIONES DEL BOT RECUPERADAS: {len(open_trades)}")
    return recovery_complete
