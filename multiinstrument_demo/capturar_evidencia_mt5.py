"""Diagnóstico de solo lectura del entorno DEMO para Forex Bot multiinstrumento.

No modifica el perfil, no selecciona símbolos y nunca envía órdenes.
No construye ni certifica deal_clock, calendarios o costes.

Debe ejecutarse por capturar_evidencia_mt5.ps1, que valida un terminal
MT5 ya abierto y pasa su ruta de forma explícita.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

SYMBOLS = ("EURUSD", "GBPUSD", "USDJPY", "XAUUSD", "BTCUSD")
SERVER = "ICMarketsSC-Demo"
UTC = timezone.utc


def _number(value):
    if value is None or isinstance(value, bool):
        return None
    if not isinstance(value, (int, float)):
        return None
    return value if math.isfinite(value) else None


def collect(api, config, now, *, clock_report):
    """Recopilar solo propiedades de consulta. Admite mocks sin conectar MT5."""
    account = api.account_info()
    terminal = api.terminal_info()
    if not account or not terminal or not getattr(terminal, "connected", False):
        raise RuntimeError("Terminal MT5 no conectado o cuenta no disponible")
    if (getattr(account, "trade_mode", None) != api.ACCOUNT_TRADE_MODE_DEMO
            or getattr(account, "server", None) != SERVER
            or getattr(account, "login", None) != config.EXPECTED_ACCOUNT_LOGIN
            or getattr(account, "currency", None) != "USD"
            or getattr(config, "EXPECTED_SERVER", None) != SERVER):
        raise RuntimeError("Cuenta DEMO no coincide con la identidad autorizada")

    positions, orders = api.positions_get(), api.orders_get()
    if positions is None or orders is None:
        raise RuntimeError("No se pudieron consultar las posiciones u órdenes")

    result = {
        "tipo": "diagnostico_lectura_no_evidencia_de_autorizacion",
        "capturado_utc": now.isoformat(),
        "server_validado": True,
        "cuenta_demo_validada": True,
        "divisa_cuenta": "USD",
        "cantidad_posiciones_abiertas": len(positions),
        "cantidad_ordenes_pendientes": len(orders),
        "reloj_independiente": clock_report,
        "instrumentos": {},
        "no_acredita": [
            "deal_clock actual y cobertura del P/L diario",
            "calendarios fechados de sesiones y rollovers",
            "comisiones, markup histórico, costes finales y slippage adverso",
            "vigencia contractual y de swap en una operación futura",
            "autorización de entradas DEMO",
        ],
    }
    for symbol in SYMBOLS:
        info, tick = api.symbol_info(symbol), api.symbol_info_tick(symbol)
        if info is None:
            result["instrumentos"][symbol] = {"status": "symbol_info_no_disponible"}
            continue
        fields = (
            "name", "visible", "select", "trade_mode", "order_mode", "filling_mode",
            "digits", "point", "trade_tick_size", "trade_tick_value", "trade_tick_value_profit",
            "trade_tick_value_loss", "trade_contract_size", "volume_min", "volume_max",
            "volume_step", "trade_stops_level", "trade_freeze_level", "spread",
            "swap_mode", "swap_long", "swap_short", "swap_rollover3days",
            "currency_base", "currency_profit", "currency_margin",
        )
        props = {}
        for name in fields:
            value = getattr(info, name, None)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                value = _number(value)
            if value is None or isinstance(value, (str, int, float, bool)):
                props[name] = value
        data = {"status": "observacion_no_acreditada", "especificacion": props}
        if tick is not None:
            data["cotizacion"] = {
                "bid": _number(getattr(tick, "bid", None)),
                "ask": _number(getattr(tick, "ask", None)),
                "epoch_raw_time": getattr(tick, "time", None),
                "epoch_raw_time_msc": getattr(tick, "time_msc", None),
                "nota": "Tiempo bruto MT5: no convertir a UTC sin calibración separada",
            }
        else:
            data["cotizacion"] = None
        result["instrumentos"][symbol] = data
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--terminal-path", type=Path, required=True)
    args = parser.parse_args()
    if not args.terminal_path.is_file() or args.terminal_path.name.lower() != "terminal64.exe":
        raise SystemExit("Terminal MT5 inválido o no encontrado")

    root = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(root))
    import config
    import MetaTrader5 as mt5
    from backtesting.diagnostics.tarea50_tick_compare import query_independent_utc

    if not mt5.initialize(path=str(args.terminal_path), timeout=10_000):
        raise SystemExit(f"No se pudo conectar a MT5: {mt5.last_error()}")
    try:
        now = datetime.now(UTC)
        try:
            clock = query_independent_utc()
            clock_report = {
                "source": clock["source"],
                "round_trip_seconds": _number(clock["round_trip_seconds"]),
                "system_minus_independent_seconds": _number(clock["system_minus_independent_seconds"]),
                "observed_utc": clock["estimated_utc_at_receipt"],
                "es_diagnostico": True,
            }
        except Exception as exc:
            clock_report = {"status": "no_verificable", "error": type(exc).__name__}
        result = collect(mt5, config, now, clock_report=clock_report)
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    finally:
        mt5.shutdown()


if __name__ == "__main__":
    main()
